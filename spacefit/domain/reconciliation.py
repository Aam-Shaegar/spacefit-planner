from typing import Literal, Self

from pydantic import Field, model_validator

from spacefit.domain.billing import Charge
from spacefit.domain.model import Identifier, Value
from spacefit.domain.visits import Stage


class Appointment(Value):
    id: Identifier
    channel: Identifier
    revision: int = Field(strict=True, ge=1)
    stage: Stage
    appointment_id: Identifier | None
    withdrawn: bool = Field(strict=True)


class PurchaseState(Value):
    id: Identifier
    channel: Identifier
    provider_id: Identifier | None
    amount: Charge
    currency: Literal["RUB"]
    status: Literal["pending", "paid", "cancelled", "refunded"]


class Register(Value):
    version: Literal[1]
    org: Identifier
    appointments: tuple[Appointment, ...]
    orders: tuple[PurchaseState, ...]

    @model_validator(mode="after")
    def unique(self) -> Self:
        for records in (self.appointments, self.orders):
            ids = [item.id for item in records]
            if len(set(ids)) != len(ids):
                raise ValueError("Повтор записи в выгрузке")
        return self


class Difference(Value):
    kind: Literal["crm", "payment"]
    id: Identifier
    reason: Literal[
        "unacknowledged", "ledger", "missing_local", "missing_remote", "mismatch", "unsettled"
    ]


class Reconciliation(Value):
    org: Identifier
    appointments: int
    orders: int
    differences: tuple[Difference, ...]
