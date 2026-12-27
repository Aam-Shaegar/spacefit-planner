import csv
from datetime import UTC, datetime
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
    NewUnit,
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
        *,
        create_only: bool = False,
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
    def change_access(self, scope: Scope, data: AccessChange) -> str: ...
    def annotations(self, scope: Scope) -> tuple[Annotation, ...]: ...
    def annotation_source(self, scope: Scope, project: str, plan_id: str) -> ExtractRequest: ...
    def example(self, scope: Scope, project: str, plan_id: str) -> Example: ...
    def assign(self, scope: Scope, issue: str, actor: str, resolve: bool) -> None: ...
    def annotate(self, scope: Scope, request: ReviewAction) -> None: ...


def csv_hint(field: str) -> str:
    if field == "source" or field.endswith("_id"):
        return (
            "Введите код до 80 символов. Допустимы латинские буквы, цифры, дефис и подчёркивание."
        )
    if field == "price":
        return "Укажите стоимость целым числом рублей от 1 до 1 000 000 000 000."
    if field == "event_at":
        return "Укажите действительную дату с часовым поясом. Пример 2026-01-15T10:00:00+03:00. Допуск в будущее 5 минут."
    if field == "status":
        return "Сопоставьте статус с одним из значений available, reserved или sold."
    if field == "rooms":
        return "Введите число комнат от 0 до 20. Для студии укажите 0."
    if field == "floor":
        return "Введите этаж от −10 до 300 целым числом."
    return "Введите название до 128 символов без переноса строки. Исключите знаки =, +, − и @ в начале."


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
                invalid.append(RowIssue(row=number, field=field, reason=csv_hint(field)))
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
        feeds: tuple[Feed, ...] = (),
    ):
        self.repo = repo
        self.plans = plans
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

    def create_unit(self, scope: Scope, body: NewUnit) -> Applied:
        row = StockRow(source="manual", event_at=datetime.now(UTC), **body.model_dump())
        return self.repo.apply(scope, [(1, row)], create_only=True)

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
