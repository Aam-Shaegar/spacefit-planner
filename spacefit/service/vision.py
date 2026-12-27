from collections.abc import Callable
from hashlib import sha256
from time import monotonic
from typing import Protocol
from uuid import uuid4

from pydantic import ValidationError

from spacefit.domain.model import PlanRevision
from spacefit.domain.quality import Source
from spacefit.domain.search import Extraction, Job, Scope
from spacefit.domain.views import Started
from spacefit.domain.vision import (
    Assignment,
    Evidence,
    ExtractRequest,
    Measurements,
    Recognition,
    Review,
    ScaleEstimate,
    Underlay,
)
from spacefit.service.assets import AssetRepository
from spacefit.service.errors import BadInput, Forbidden, Missing, Unavailable
from spacefit.service.ports import BlobStore, Extractor
from spacefit.service.scale import ScaleCalibrator, proposal
from spacefit.service.search import RevisionWriter


class VisionStore(Protocol):
    def policy(self, scope: Scope) -> dict | None: ...
    def start(
        self,
        scope: Scope,
        request: ExtractRequest,
        run: Assignment,
        shadow: str | None,
        operation: str,
        revision: int = 0,
    ) -> str: ...
    def read(self, scope: Scope, identifier: str, internal: bool = False) -> Recognition: ...
    def finish(
        self, job: Job, digest: str, elapsed: int, summary: dict, publish: Callable[[], None]
    ) -> None: ...
    def source(self, scope: Scope, plan_id: str) -> Underlay: ...
    def withdraw(self, scope: Scope, plan_id: str) -> None: ...


def select_lane(
    policy: dict | None,
    primary: str,
    candidate: str | None,
    operation: str,
    source: Source = "scan",
    artifact: str | None = None,
) -> tuple[Assignment, str | None]:
    if not primary:
        raise Unavailable("Распознавание отключено. Доступны ручной ввод и каталог.")
    if policy:
        if policy["baseline"] != primary or (
            policy["phase"] != "primary"
            and (policy["candidate"] != candidate or policy.get("artifact") != artifact)
        ):
            raise Unavailable("Проверьте назначение модели")
        if (
            candidate
            and policy["phase"] == "canary"
            and source in policy.get("sources", ("pdf", "scan", "photo"))
            and int(operation[:12], 16) % 20 == 0
        ):
            return Assignment(version=candidate, lane="canary"), None
    return Assignment(version=primary, lane="primary"), candidate if policy and policy[
        "phase"
    ] == "shadow" else None


def layer(identifier: str, digest: str) -> str:
    return f"layers/{identifier}/{digest}.json"


class VisionService:
    def __init__(
        self,
        repo: VisionStore,
        assets: AssetRepository,
        store: BlobStore | None,
        writer: RevisionWriter,
        primary: str,
        candidate: str | None,
        artifact: str | None = None,
    ):
        self.repo = repo
        self.assets = assets
        self.store = store
        self.writer = writer
        self.primary = primary
        self.candidate = candidate
        self.artifact = artifact

    def start(self, scope: Scope, request: ExtractRequest) -> Started:
        asset = self.assets.lookup(scope, request.asset_id)
        if request.page >= len(asset.pages):
            raise BadInput("page", "Страница отсутствует")
        digest = sha256(
            f"{scope.org}/{scope.project}/{asset.sha256}/{request.page}/{request.crop.model_dump_json()}".encode()
        ).hexdigest()
        source: Source = request.source or ("pdf" if asset.mime == "application/pdf" else "scan")
        if source == "pdf" and asset.mime != "application/pdf":
            raise BadInput("source", "Проверьте тип исходника")
        request = request.model_copy(update={"source": source})
        current = self.repo.policy(scope)
        run, backup = select_lane(
            current, self.primary, self.candidate, digest, source, self.artifact
        )
        return Started(
            id=self.repo.start(
                scope, request, run, backup, digest, current["revision"] if current else 0
            )
        )

    def result(self, scope: Scope, identifier: str) -> Extraction:
        record = self.repo.read(scope, identifier)
        if not record.layer_hash or not self.store:
            raise Missing("Пока нет слоя разметки")
        raw = self.store.read(scope, layer(record.id, record.layer_hash))
        if sha256(raw).hexdigest() != record.layer_hash:
            raise Unavailable("Проверка сохранённого слоя не пройдена")
        return Extraction.model_validate_json(raw)

    def estimate(self, scope: Scope, identifier: str, measures: Measurements) -> ScaleEstimate:
        record = self.repo.read(scope, identifier)
        result = self.result(scope, identifier)
        estimate = ScaleCalibrator().fit(measures, result)
        if estimate.status == "ready" and estimate.calibration:
            asset = self.assets.lookup(scope, record.request.asset_id)
            calibration = estimate.calibration.model_copy(
                update={"rotation": record.request.crop.rotation}
            )
            estimate = estimate.model_copy(update={"calibration": calibration})
            try:
                draft = proposal(result, estimate, uuid4().hex, asset.mime)
                if record.request.source:
                    draft = draft.model_copy(update={"source": record.request.source})
            except ValueError:
                return estimate.model_copy(
                    update={
                        "status": "needs_measurement",
                        "calibration": None,
                        "reasons": ("Проверьте размеры и внутренние контуры вручную",),
                    }
                )
            return estimate.model_copy(update={"proposed": draft})
        return estimate

    def review(self, scope: Scope, review: Review, signed_in: bool) -> Started:
        if not review.confirmed:
            raise BadInput("confirmed", "Подтвердите двери и размеры")
        if review.allow_training and not signed_in:
            raise Forbidden("Для передачи разметки войдите в аккаунт")
        record = self.repo.read(scope, review.prediction_id)
        estimate = self.estimate(scope, review.prediction_id, review.measures)
        base = estimate.proposed
        if not base:
            raise BadInput("marks", " ".join(estimate.reasons))
        if review.plan.tolerance_mm < base.tolerance_mm:
            raise BadInput("plan.toleranceMm", "Допуск меньше рассчитанной погрешности")
        try:
            plan = PlanRevision.model_validate(
                {
                    **review.plan.model_dump(),
                    "source": base.source,
                    "calibration": base.calibration,
                    "checked": True,
                    "reviewed_by": scope.actor,
                    "extractor": record.assignment.version,
                }
            )
        except ValidationError as error:
            raise BadInput("plan", "Проверьте контуры, двери и препятствия") from error
        changed = any(
            getattr(base, field) != getattr(plan, field)
            for field in ("rooms", "doors", "windows", "obstacles", "tolerance_mm")
        )
        evidence = Evidence(
            prediction_id=record.id,
            measures=review.measures,
            allow_training=review.allow_training,
            corrected=changed,
        )
        self.writer.append(
            scope,
            plan,
            review.expected,
            asset_id=record.request.asset_id,
            page=record.request.page,
            evidence=evidence,
        )
        return Started(id=plan.id)


class VisionWorker:
    def __init__(
        self,
        repo: VisionStore,
        assets: AssetRepository,
        store: BlobStore,
        clients: tuple[Extractor, ...],
    ):
        self.repo = repo
        self.assets = assets
        self.store = store
        self.models = {client.version: client for client in clients}

    def run(self, job: Job) -> dict:
        scope = job.scope
        record = self.repo.read(scope, job.id, internal=True)
        client = self.models.get(record.assignment.version)
        if not client:
            raise Unavailable("Не подключена назначенная модель")
        request = record.request
        asset = self.assets.lookup(scope, request.asset_id)
        if not record.layer_hash:
            url = self.store.read_url(scope, f"assets/{request.asset_id}", 90)
            start = monotonic()
            result = client.extract(
                scope, url, request.page, digest=asset.sha256, crop=request.crop
            )
            elapsed = round((monotonic() - start) * 1000)
            raw = result.model_dump_json(by_alias=True).encode()
            digest = sha256(raw).hexdigest()
            key = layer(job.id, digest)
            summary = {
                "method": result.method,
                "perspective": result.perspective,
                "shape": sha256(
                    result.model_copy(update={"version": "comparison"}).model_dump_json().encode()
                ).hexdigest(),
                "openings": len(result.openings),
                "rooms": len(result.rooms),
                "warnings": len(result.warnings),
                "labels": len(result.labels),
                "widthPx": result.width_px,
                "heightPx": result.height_px,
            }
            self.repo.finish(
                job,
                digest,
                elapsed,
                summary,
                lambda: self.store.put(scope, key, raw, "application/json"),
            )
        return {"predictionId": job.id, "version": record.assignment.version}
