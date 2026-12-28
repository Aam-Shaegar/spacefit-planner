from typing import Literal

from pydantic import AwareDatetime, Field, StrictBool

from spacefit.domain.model import Identifier, Value


class LaunchContext(Value):
    version: int = Field(strict=True, ge=0)
    environment: Literal["development", "staging", "production"]
    settings_version: int = Field(strict=True, ge=0)
    catalog_revision: Identifier
    stock_version: int = Field(strict=True, ge=0)


class LaunchReview(Value):
    operations: Identifier | None
    support: Identifier | None
    withdrawal: Identifier | None
    stock: StrictBool
    visits: StrictBool
    recovery: StrictBool
    disputes: StrictBool

    def invalid_role(self, team: dict[str, str]) -> str | None:
        if self.operations and team.get(self.operations) != "admin":
            return "operations"
        if self.withdrawal and team.get(self.withdrawal) != "admin":
            return "withdrawal"
        if self.support and team.get(self.support) not in {"admin", "editor", "sales"}:
            return "support"
        return None


class LaunchChange(Value):
    expected: LaunchContext
    review: LaunchReview


class LaunchStatus(Value):
    context: LaunchContext
    review: LaunchReview
    updated_at: AwareDatetime | None
    can_check_stock: bool
    accepts_visits: bool
    recheck: tuple[Literal["stock", "visits", "recovery", "disputes"], ...]
