from datetime import date
from typing import Literal

from pydantic import AwareDatetime, EmailStr, Field, SecretStr

from spacefit.domain.model import Identifier, Value
from spacefit.domain.widget import Choice

Stage = Literal["requested", "confirm_stock", "confirmed", "visited", "missed", "cancelled"]


class ConnectionProfile(Value):
    org: Identifier
    id: Identifier
    url: str
    key: SecretStr = Field(min_length=32)
    webhook: SecretStr = Field(min_length=32)


class Proof(Value):
    challenge: Identifier
    code: str = Field(pattern="^[0-9]{6}$")


class Contact(Value):
    id: Identifier
    email: EmailStr


class Submission(Choice):
    updates: bool = Field(default=False, strict=True)
    email: EmailStr
    confirmation: Identifier | None = None
    consent: bool
    consent_version: Literal[1]
    appointment_at: AwareDatetime
    settings_version: int | None = Field(default=None, ge=0, strict=True)


class Lead(Value):
    updates: bool = False
    internal: bool = False
    time_zone: str = "UTC"
    id: Identifier
    unit_id: Identifier
    plan_id: Identifier
    layout_id: Identifier | None
    appointment_at: AwareDatetime
    stage: Stage
    revision: int
    delivery: Literal["pending", "running", "failed", "complete", "cancelled"]
    created_at: AwareDatetime


NoticeState = Literal["pending", "sending", "sent", "skipped", "failed"]


class Assignment(Value):
    expected: int = Field(ge=0, strict=True)
    revision: int = Field(ge=1, strict=True)
    actor: Identifier | None


class Representative(Value):
    actor: Identifier
    email: EmailStr


class Sale(Lead):
    assignee: Identifier | None = None
    assignee_email: EmailStr | None = None
    assignment: int = 0
    buyer_notice: NoticeState | None = None
    desk_notice: NoticeState | None = None
    building: str = ""
    floor: int | None = None
    email: EmailStr | None
    delivered_at: AwareDatetime | None
    crm_id: Identifier | None
    minutes: int
    complaint: bool
    attempts: int
    operator: Identifier | None
    can_view: bool


class SalesQuery(Value):
    assigned: Literal["all", "mine", "free"] = "all"
    day: date | None = None
    query: str = Field(default="", max_length=128)
    stage: Literal["all", "waiting", "confirmed", "completed", "failed"] = "all"
    offset: int = Field(default=0, ge=0, le=2_147_483_647, strict=True)
    limit: int = Field(default=25, ge=1, le=100, strict=True)


class SalesPage(Value):
    viewer: Identifier | None = None
    team: tuple[Representative, ...] = ()
    rows: tuple[Sale, ...]
    total: int
    waiting: int
    confirmed: int
    completed: int
    failed: int
    offset: int


class Decision(Value):
    expected: int = Field(ge=1)
    stage: Stage
    stock_confirmed: bool = False
    minutes: int = Field(ge=0, le=1440)
    complaint: bool = False

    def accepts(self, stage: Stage) -> bool:
        if stage == self.stage:
            return True
        return self.stage in {
            "requested": {"confirmed", "cancelled"},
            "confirm_stock": {"confirmed", "cancelled"},
            "confirmed": {"visited", "missed", "cancelled"},
        }.get(stage, set())


class Outcome(Decision):
    version: Literal[1]
    event_id: Identifier
    lead_id: Identifier
    appointment_id: Identifier
    occurred_at: AwareDatetime


class Withdrawal(Value):
    version: Literal[1] = 1
    event_id: Identifier
    lead_id: Identifier
    revision: int
    occurred_at: AwareDatetime
    stage: Stage
    withdrawn: Literal[True] = True


class CrmMessage(Value):
    version: Literal[1] = 1
    event_id: Identifier
    lead_id: Identifier
    revision: int
    occurred_at: AwareDatetime
    unit_id: Identifier
    plan_id: Identifier
    layout_id: Identifier | None
    layout_url: str | None = None
    expires_at: AwareDatetime | None = None
    appointment_at: AwareDatetime
    email: EmailStr
    verified_at: AwareDatetime
    consent_version: Literal[1]
    consent_at: AwareDatetime
    stage: Stage
    minutes: int
    complaint: bool


class Receipt(Value):
    event_id: Identifier
    lead_id: Identifier
    appointment_id: Identifier


class Pending(Value):
    profile: Identifier
    message: CrmMessage | Withdrawal


class ChannelStatus(Value):
    internal: bool = False
    enabled: bool
    email_ready: bool
