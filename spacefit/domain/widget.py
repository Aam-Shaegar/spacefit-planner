from collections.abc import Callable
from typing import Literal

from pydantic import UUID4, AwareDatetime, Field, field_validator

from spacefit.domain.catalog import valid_origin
from spacefit.domain.model import Identifier, Value
from spacefit.domain.views import SessionInfo

PilotMode = Literal["off", "enroll", "resume"]


class WidgetRequest(Value):
    org: Identifier
    complex_id: Identifier
    parent: str
    visitor: UUID4 | None = None

    @field_validator("parent")
    @classmethod
    def origin(cls, origin: str) -> str:
        return valid_origin(origin)


class WidgetSession(Value):
    token: str
    session: SessionInfo


class Choice(Value):
    unit_id: Identifier
    layout_id: Identifier | None = None


class Campaign(Value):
    complex_id: Identifier
    confirmed: bool
    benchmark: int | None = Field(default=None, ge=0, le=10**12)


class TrialCost(Value):
    expense: int = Field(ge=0, le=10**12)
    benchmark: int = Field(ge=0, le=10**12)


class Trial(Value):
    id: Identifier
    complex_id: Identifier
    started_at: AwareDatetime
    stopped_at: AwareDatetime | None
    target_per_arm: int
    baseline: float
    uplift: float
    window_days: int
    benchmark: int | None
    expense: int | None
    standard: int
    widget: int


class Complex(Value):
    id: Identifier
    name: str
    city: str
    active: bool
    units: int


class TrialBoard(Value):
    complexes: tuple[Complex, ...]
    trials: tuple[Trial, ...]


class TrialConfig(Value):
    target_per_arm: int = 8200
    baseline: float = 0.05
    uplift: float = 0.01
    window_days: int = 30


def allocate(
    standard: int, widget: int, quota: int, draw: Callable[[int], int]
) -> Literal["standard", "widget"] | None:
    remaining = 2 * quota - standard - widget
    if remaining <= 0:
        return None
    return "standard" if draw(remaining) < quota - standard else "widget"
