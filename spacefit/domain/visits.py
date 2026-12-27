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
    email: EmailStr
    confirmation: Identifier | None = None
    consent: bool
    consent_version: Literal[1]
    appointment_at: AwareDatetime


class Lead(Value):
    id: Identifier
    unit_id: Identifier
    plan_id: Identifier
    layout_id: Identifier | None
    appointment_at: AwareDatetime
    stage: Stage
    revision: int
    delivery: Literal["pending", "running", "failed", "complete", "cancelled"]
    created_at: AwareDatetime


class Sale(Lead):
    email: EmailStr | None
    delivered_at: AwareDatetime | None
    crm_id: Identifier | None
    minutes: int
    complaint: bool
    attempts: int
    operator: Identifier | None
    can_view: bool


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
    enabled: bool
    email_ready: bool
