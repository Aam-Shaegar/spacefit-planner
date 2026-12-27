import re
from datetime import UTC, datetime, timedelta
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import AwareDatetime, EmailStr, Field, SecretStr, field_validator, model_validator

from spacefit.domain.assets import Asset
from spacefit.domain.model import Identifier, Name, PlanRevision, Value
from spacefit.domain.vision import Crop, Measurements


class NewUnit(Value):
    complex_id: Identifier
    complex: Name
    city: Name
    building_id: Identifier
    building: Name
    unit_id: Identifier
    type_id: Identifier
    rooms: int = Field(ge=0, le=20)
    floor: int = Field(ge=-10, le=300)
    price: int = Field(gt=0, le=10**12)
    status: Literal["available", "reserved", "sold"]

    @field_validator("complex", "building", "city")
    @classmethod
    def printable(cls, value: str) -> str:
        if not value.isprintable() or value.startswith(("=", "+", "-", "@")):
            raise ValueError("Недопустимый текст")
        return value


class StockOrigin(Value):
    source: Identifier


class StockRow(NewUnit, StockOrigin):
    event_at: AwareDatetime

    @field_validator("event_at")
    @classmethod
    def clock(cls, value: datetime) -> datetime:
        if value > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Время события в будущем")
        return value


class Feed(Value):
    org: Identifier
    source: Identifier
    actor: Identifier
    key: SecretStr = Field(min_length=32, max_length=512)


class ChangeSet(Value):
    previous_at: AwareDatetime | None = None
    version: Literal[1] = 1
    rows: tuple[StockRow, ...] = Field(min_length=1, max_length=2000)


class Inventory(Value):
    source: Identifier
    as_of: AwareDatetime
    available: tuple[Identifier, ...] = Field(max_length=100000)
    confirmed_empty: bool = False

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if not self.available and not self.confirmed_empty:
            raise ValueError("Подтвердите пустой остаток")
        if len(set(self.available)) != len(self.available):
            raise ValueError("Повтор квартиры в снимке")
        if self.as_of > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Будущий снимок")
        return self


class RowIssue(Value):
    row: int
    reason: Name
    field: str


class Preview(Value):
    id: Identifier
    accepted: int
    rows: tuple[StockRow, ...]
    errors: tuple[RowIssue, ...]


class CsvInput(Value):
    csv: str = Field(min_length=1, max_length=2_000_000)


class Applied(Value):
    applied: int = 0
    ignored: int = 0
    errors: tuple[RowIssue, ...] = ()


class PlanDraft(Value):
    plan: PlanRevision
    expected: Identifier | None = None
    confirmed: bool


class Publication(Value):
    revision: Identifier
    expected_published: Identifier | None = None
    source: Identifier
    publish_allowed: bool
    display_allowed: bool
    measurements_checked: bool


class Published(Value):
    revision: Identifier
    plan_id: Identifier
    recalculations: int


class AssignmentChange(Value):
    assignee: Identifier
    resolve: bool = False


class ReviewAction(Value):
    project: Identifier
    plan_id: Identifier
    action: Literal["annotated", "approved", "rejected"]
    geometry: PlanRevision | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.action == "annotated") != bool(self.geometry):
            raise ValueError("Разметку изменяет только первый специалист")
        if self.geometry and (self.geometry.id != self.plan_id or not self.geometry.checked):
            raise ValueError("Укажите подтверждённую геометрию этой версии")
        return self


Role = Literal["admin", "editor", "sales", "annotator"]


class AccessChange(Value):
    email: EmailStr
    role: Role | None


class Theme(Value):
    primary: str = Field(default="#6746c3", pattern="^#[0-9a-fA-F]{6}$")


class Tariff(Value):
    name: Name = "Пилот"
    onboarding: int = Field(default=0, ge=0, le=10**10)
    complex_month: int = Field(default=0, ge=0, le=10**10)
    plan_limit: int = Field(default=100, ge=0, le=10**6)


class Channels(Value):
    crm: Identifier | None = None
    payment: Identifier | None = None


def valid_origin(origin: str) -> str:
    parsed = urlsplit(origin)
    host = parsed.hostname or ""
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host) or ".." in host:
        raise ValueError("Укажите домен без пути")
    port = parsed.port
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and host in {"127.0.0.1", "localhost"}
    ):
        raise ValueError("Укажите HTTPS")
    if port in (0, 443 if parsed.scheme == "https" else 80):
        raise ValueError("Уберите порт по умолчанию")
    address = f"{parsed.scheme}://{host}" + (f":{port}" if port else "")
    if origin != address:
        raise ValueError("Укажите точный адрес сайта без пути, завершающего слеша и параметров")
    return origin


class Organization(Value):
    name: Name
    domains: tuple[str, ...] = Field(default=(), max_length=50)
    theme: Theme = Theme()
    tariff: Tariff = Tariff()
    channels: Channels = Channels()

    @field_validator("domains")
    @classmethod
    def allowed(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(valid_origin(url) for url in value))


class StaffMember(Value):
    actor: Identifier
    role: Role
    email: EmailStr | None = None


class ProblemRow(Value):
    id: Identifier
    row_no: int | None
    detail: str
    assignee: Identifier
    batch: Identifier | None


class Drawing(Value):
    type_id: Identifier
    asset: Asset


class Version(Value):
    revision: Identifier
    plan_id: Identifier
    type_id: Identifier
    old_id: Identifier | None
    actor: Identifier
    source: Identifier
    published_at: AwareDatetime


class TypeSummary(Value):
    stopped: bool = False
    type_id: Identifier
    source: Identifier
    current_id: Identifier
    published_id: Identifier | None
    title: str
    checked: bool
    quantity: int
    available: int


class Batch(Value):
    id: Identifier
    kind: str
    job: Identifier | None
    state: str | None
    ready_at: AwareDatetime | None
    received_at: AwareDatetime
    accepted: int
    result: dict | None


class ActionRecord(Value):
    actor: Identifier
    action: str
    subject: str
    occurred_at: AwareDatetime


class Listing(Value):
    id: Identifier
    type_id: Identifier
    price: int
    status: str
    event_at: AwareDatetime
    source: Identifier
    complex_id: Identifier
    building_id: Identifier
    complex: Name
    city: Name
    building: Name
    rooms: int
    floor: int


class Board(Value):
    organization: Organization | None
    revision: Identifier
    team: tuple[StaffMember, ...]
    issues: tuple[ProblemRow, ...]
    open_issues: int
    publications: tuple[Version, ...]
    drawings: tuple[Drawing, ...]
    types: tuple[TypeSummary, ...]
    batches: tuple[Batch, ...]
    units: tuple[Listing, ...]
    events: tuple[ActionRecord, ...]
    searches: int
    verified: int


class Annotation(Value):
    project: Identifier
    plan_id: Identifier
    state: str
    annotator: Identifier | None


class Example(Annotation):
    plan: PlanRevision
    measures: Measurements
    crop: Crop
    width_px: int
    height_px: int
