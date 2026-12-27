from hashlib import sha256
from typing import Protocol

from spacefit.domain.model import Identifier
from spacefit.domain.operations import (
    Event,
    EvidenceRecord,
    PairStats,
    QualityReview,
    Rollout,
    RolloutStatus,
    Runtime,
    Stopped,
    StopPublication,
    Trial,
)
from spacefit.domain.quality import Quality, QualityBatch, Source, evaluate
from spacefit.domain.search import Scope
from spacefit.service.errors import BadInput, Conflict, Unavailable


class OperationsStore(Protocol):
    def status(self, scope: Scope, runtime: Runtime) -> RolloutStatus: ...
    def change(self, scope: Scope, runtime: Runtime, command: Rollout) -> Event: ...
    def submit(
        self, scope: Scope, digest: str, data: QualityBatch, metrics: tuple[Quality, ...]
    ) -> EvidenceRecord: ...
    def review(self, scope: Scope, command: QualityReview) -> EvidenceRecord: ...
    def stop(self, scope: Scope, command: StopPublication) -> Stopped: ...


def authorize_change(
    runtime: Runtime,
    current: Trial,
    pairs: tuple[PairStats, ...],
    qualified: tuple[Source, ...],
    command: Rollout,
    run_id: Identifier,
) -> Trial:
    if current.revision != command.expected:
        raise Conflict(str(current.revision))
    if command.phase == "primary":
        if current.phase == "primary":
            raise Conflict(str(current.revision))
        return current.model_copy(update={"phase": "primary", "revision": current.revision + 1})
    if not runtime.baseline or not runtime.candidate or runtime.baseline == runtime.candidate:
        raise Unavailable("Подключите две разные совместимые версии распознавания")
    if not runtime.development and not runtime.artifact:
        raise Unavailable("Укажите контрольную сумму весов кандидата")
    if command.phase == "shadow":
        if current.phase != "primary":
            raise Conflict(str(current.revision))
        return Trial(
            phase="shadow",
            baseline=runtime.baseline,
            candidate=runtime.candidate,
            artifact=runtime.artifact,
            run_id=run_id,
            revision=current.revision + 1,
        )
    if (
        current.phase != "shadow"
        or current.baseline != runtime.baseline
        or current.candidate != runtime.candidate
        or current.artifact != runtime.artifact
    ):
        raise BadInput("phase", "Сначала проверьте эти же сборки на копиях заданий")
    by_source = {pair.source: pair for pair in pairs}
    for source in command.sources:
        pair = by_source.get(source)
        if not pair or not pair.pairs or pair.pending or pair.failed or pair.lost_rooms:
            raise BadInput(
                "sources", f"{source} · Нужны завершённые пары без сбоев и потери комнат"
            )
        if not runtime.development and source not in qualified:
            raise BadInput(
                "sources", f"{source} · Нет принятого независимого отчёта, прошедшего все пороги"
            )
    return current.model_copy(
        update={"phase": "canary", "sources": command.sources, "revision": current.revision + 1}
    )


class Operations:
    def __init__(self, repo: OperationsStore, runtime: Runtime):
        self.repo = repo
        self.runtime = runtime

    def status(self, scope: Scope) -> RolloutStatus:
        return self.repo.status(scope, self.runtime)

    def change(self, scope: Scope, command: Rollout) -> Event:
        return self.repo.change(scope, self.runtime, command)

    def submit(self, scope: Scope, data: QualityBatch) -> EvidenceRecord:
        digest = sha256(data.model_dump_json(by_alias=True).encode()).hexdigest()
        return self.repo.submit(scope, digest, data, evaluate(data))
