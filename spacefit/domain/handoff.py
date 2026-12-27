from datetime import datetime
from typing import Literal, Self

from pydantic import model_validator

from spacefit.domain.model import Identifier, Value
from spacefit.domain.quality import Digest

Action = Literal["export", "suspend"]


class HandoffRequest(Value):
    id: Identifier
    kind: Action
    revision: Identifier
    recipient_digest: Digest | None = None

    @model_validator(mode="after")
    def recipient_for_export(self) -> Self:
        if (self.kind == "export") != (self.recipient_digest is not None):
            raise ValueError("Хеш получателя нужен только при выгрузке")
        return self


class Handoff(HandoffRequest):
    state: Literal["ready", "expired", "revoked", "complete", "resumed"]
    created_at: datetime
    expires_at: datetime
    archive_digest: Digest | None


class Activity(Value):
    running: int
    deliveries: int
    meetings: int
    orders: int

    @property
    def waiting(self) -> bool:
        return bool(self.running or self.deliveries or self.meetings or self.orders)


class Handoffs(Value):
    revision: Identifier
    activity: Activity
    requests: tuple[Handoff, ...]
