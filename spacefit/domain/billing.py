from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator

from spacefit.domain.catalog import valid_origin
from spacefit.domain.model import Identifier, Value
from spacefit.domain.visits import ConnectionProfile

Money = Annotated[int, Field(strict=True, ge=0, le=10**14)]
Charge = Annotated[int, Field(strict=True, gt=0, le=10**10)]
Quantity = Annotated[int, Field(strict=True, gt=0, le=10000)]
PaymentStatus = Literal["paid", "cancelled", "refunded"]


class Offer(Value):
    sku: Identifier
    quantity: Quantity
    amount: Charge
    currency: Literal["RUB"]


class PaymentProfile(ConnectionProfile):
    checkout_origin: str
    offer: Offer

    @field_validator("checkout_origin")
    @classmethod
    def checkout_host(cls, origin: str) -> str:
        return valid_origin(origin)


class Order(Offer):
    id: Identifier
    channel: Identifier
    status: Literal["pending", "paid", "cancelled", "refunded"]
    created_at: AwareDatetime


class Checkout(Offer):
    version: Literal[1] = 1
    order_id: Identifier
    return_url: str


class PaymentLink(Value):
    order_id: Identifier
    provider_id: Identifier
    amount: Charge
    currency: Literal["RUB"]
    checkout_url: str = Field(max_length=2048)


class PaymentEvent(Value):
    version: Literal[1]
    event_id: Identifier
    order_id: Identifier
    provider_id: Identifier
    amount: Charge
    currency: Literal["RUB"]
    status: PaymentStatus
    occurred_at: AwareDatetime


class Purchase(Value):
    order: Order
    checkout_url: str | None = None


class Spending(Value):
    kind: Literal["purchase", "refund", "comparison"]
    units: int
    occurred_at: AwareDatetime


class Balance(Value):
    credits: int
    reserved: int
    orders: tuple[Order, ...]
    entries: tuple[Spending, ...]
    offer: Offer | None = None


class Quote(Value):
    operation: str | None = None
    units: Literal[0, 1] = 0
    credits: int = 0
    reserved: int = 0
    pending: str | None = None


class Availability(Value):
    active: bool = Field(strict=True)
    expected: Identifier


class StatementInput(Value):
    period: date
    tariff: str = Field(max_length=128)
    onboarding: Money
    complex_month: Money
    complexes: tuple[Identifier, ...]
    compute: Money
    storage: Money
    review: Money
    support: Money
    received: Money


class Statement(StatementInput):
    recorded_at: AwareDatetime


class Billing(Value):
    period: date
    tariff: str
    onboarding: int
    complex_month: int
    complexes: tuple[Identifier, ...]
    plan_limit: int
    processed: int
    reserved: int
    searches: int
    statements: tuple[Statement, ...]
