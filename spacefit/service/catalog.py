import csv
from datetime import datetime
from io import StringIO
from secrets import compare_digest
from typing import Protocol
from uuid import uuid4

from pydantic import ValidationError

from spacefit.domain.catalog import (
    AccessChange,
    Annotation,
    Applied,
    Board,
    Example,
    Feed,
    Inventory,
    Organization,
    PlanDraft,
    Preview,
    Publication,
    Published,
    ReviewAction,
    RowIssue,
    StockRow,
)
from spacefit.domain.model import PlanRevision
from spacefit.domain.search import Job, Scope
from spacefit.domain.views import Started
from spacefit.domain.vision import ExtractRequest
from spacefit.service.errors import BadInput, Forbidden, Unauthenticated
from spacefit.service.search import RevisionWriter

COLUMNS = tuple(StockRow.model_fields)


class CatalogStore(Protocol):
    def preview(self, scope: Scope, report: Preview, valid: list[tuple[int, StockRow]]) -> None: ...
    def apply(
        self,
        scope: Scope,
        rows: list[tuple[int, StockRow]],
        job: Job | None = None,
        previous_at: datetime | None = None,
    ) -> Applied: ...
    def report(self, scope: Scope, identifier: str) -> Preview: ...
    def confirm(self, scope: Scope, identifier: str) -> str: ...
    def pending(self, job: Job) -> list[tuple[int, StockRow]]: ...
    def inventory(self, scope: Scope, data: Inventory) -> str: ...
    def reconcile(self, job: Job) -> dict: ...
    def publish(self, scope: Scope, publication: Publication) -> Published: ...
    def board(self, scope: Scope) -> Board: ...
    def plan(self, scope: Scope, type_id: str) -> PlanRevision: ...
    def accelerate(self, scope: Scope, identifier: str) -> None: ...
    def configure(self, scope: Scope, data: Organization) -> None: ...
    def change_access(self, scope: Scope, data: AccessChange) -> str: ...
    def annotations(self, scope: Scope) -> tuple[Annotation, ...]: ...
    def annotation_source(self, scope: Scope, project: str, plan_id: str) -> ExtractRequest: ...
    def example(self, scope: Scope, project: str, plan_id: str) -> Example: ...
    def assign(self, scope: Scope, issue: str, actor: str, resolve: bool) -> None: ...
    def annotate(self, scope: Scope, request: ReviewAction) -> None: ...


def parse_csv(text: str) -> tuple[list[tuple[int, StockRow]], tuple[RowIssue, ...]]:
    reader = csv.reader(StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    valid = []
    invalid = []
    keys = set()
    try:
        if tuple(next(reader, ())) != COLUMNS:
            raise BadInput("csv", "Заголовок не совпадает с образцом")
        for number, record in enumerate(reader, 2):
            if number > 2001:
                raise BadInput("csv", "За один раз можно проверить 2000 строк")
            if len(record) != len(COLUMNS):
                invalid.append(RowIssue(row=number, reason="Проверьте число колонок", field="row"))
                continue
            try:
                row = StockRow.model_validate(dict(zip(COLUMNS, record, strict=True)))
            except ValidationError as error:
                field = str(error.errors()[0]["loc"][0])
                invalid.append(RowIssue(row=number, field=field, reason="Проверьте значение поля"))
                continue
            identity = row.unit_id, row.event_at
            if identity in keys:
                invalid.append(
                    RowIssue(row=number, field="unit_id", reason="Повтор события квартиры")
                )
                continue
            keys.add(identity)
            valid.append((number, row))
    except csv.Error as error:
        raise BadInput("csv", f"Проверьте кавычки у строки {reader.line_num}") from error
    if not valid and not invalid:
        raise BadInput("csv", "Нет данных после заголовка")
    return valid, tuple(invalid)


class CatalogSync:
    def __init__(
        self,
        repo: CatalogStore,
        plans: RevisionWriter,
        local: bool = False,
        feeds: tuple[Feed, ...] = (),
    ):
        self.repo = repo
        self.plans = plans
        self.local = local
        self.feeds = feeds
        if len({f.key.get_secret_value() for f in feeds}) != len(feeds):
            raise ValueError("Нужен уникальный ключ каждого источника")

    def for_feed(self, key: str, sources: set[str]) -> Scope:
        for feed in self.feeds:
            if compare_digest(key.encode(), feed.key.get_secret_value().encode()):
                if sources != {feed.source}:
                    raise Forbidden("Ключ другого источника")
                return Scope(org=feed.org, project="catalog", actor=feed.actor)
        raise Unauthenticated("Ключ потока отозван или не зарегистрирован")

    def configure(self, scope: Scope, data: Organization) -> None:
        if not self.local and any(not origin.startswith("https://") for origin in data.domains):
            raise BadInput("domains", "Укажите HTTPS")
        self.repo.configure(scope, data)

    def preview(self, scope: Scope, text: str) -> Preview:
        valid, errors = parse_csv(text)
        report = Preview(
            id=uuid4().hex,
            accepted=len(valid),
            errors=errors,
            rows=tuple(row for _, row in valid[:50]),
        )
        self.repo.preview(scope, report, valid)
        return report

    def apply(
        self,
        scope: Scope,
        rows: list[tuple[int, StockRow]],
        job: Job | None = None,
        previous_at: datetime | None = None,
    ) -> Applied:
        if previous_at is not None and len(rows) != 1:
            raise BadInput("previousAt", "Для ручной правки выберите одну квартиру")
        return self.repo.apply(scope, rows, job, previous_at)

    def import_csv(self, job: Job) -> dict:
        rows = self.repo.pending(job)
        return self.apply(job.scope, rows, job).model_dump(mode="json", by_alias=True)

    def draft(self, scope: Scope, body: PlanDraft) -> Started:
        if not body.confirmed:
            raise BadInput("confirmed", "Проверьте размеры и контуры")
        if body.plan.source in {"scan", "pdf", "photo"}:
            raise BadInput("source", "Сохраните распознанный план через проверку масштаба")
        try:
            plan = PlanRevision.model_validate(
                {
                    **body.plan.model_dump(),
                    "checked": True,
                    "reviewed_by": scope.actor,
                    "source": "partner",
                    "calibration": None,
                    "extractor": "manual",
                }
            )
        except ValidationError as error:
            raise BadInput("plan", "Проверьте комнаты, проёмы и препятствия") from error
        self.plans.append(scope, plan, body.expected)
        return Started(id=plan.id)

    def publish(self, scope: Scope, publication: Publication) -> Published:
        if not publication.publish_allowed or not publication.display_allowed:
            raise Forbidden("Требуются раздельные права на публикацию и показ")
        if not publication.measurements_checked:
            raise BadInput("measurementsChecked", "Сверьте масштаб")
        return self.repo.publish(scope, publication)
