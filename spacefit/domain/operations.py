from datetime import datetime
from typing import Literal, Self

from pydantic import Field, StrictBool, model_validator

from spacefit.domain.model import Identifier, Value
from spacefit.domain.quality import Digest, Quality, Source, Version

Phase = Literal["primary", "shadow", "canary"]
SOURCES: tuple[Source, ...] = ("pdf", "scan", "photo")


class Rollout(Value):
    phase: Phase
    expected: int = Field(ge=0, strict=True)
    sources: tuple[Source, ...] = Field(default=(), max_length=3)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len(set(self.sources)) < len(self.sources) or bool(self.sources) != (
            self.phase == "canary"
        ):
            raise ValueError("Укажите источники только для этапа 5%")
        return self


class Runtime(Value):
    baseline: Version | None
    candidate: Version | None
    artifact: Digest | None
    development: bool


class Trial(Value):
    phase: Phase = "primary"
    revision: int = 0
    run_id: Identifier | None = None
    baseline: Version | None = None
    candidate: Version | None = None
    artifact: Digest | None = None
    sources: tuple[Source, ...] = ()
    changed_at: datetime | None = None


class PairStats(Value):
    source: Source
    pairs: int
    failed: int
    pending: int
    changed: int
    lost_rooms: int
    slower_by_ms: float | None


class Effects(Value):
    withdrawn: int = 0
    rechecks: int = 0
    stopped: int = 0
    unpublished: int = 0
    recalculations: int = 0


class Event(Value):
    revision: int
    phase: Phase
    reason: str
    run_id: Identifier
    baseline: Version
    candidate: Version
    sources: tuple[Source, ...]
    changed_at: datetime
    effects: Effects


class QualityReview(Value):
    digest: Digest
    accept: StrictBool


class EvidenceRecord(Value):
    digest: Digest
    version: Version
    artifact: Digest
    protocol: Digest
    synthetic: bool
    metrics: tuple[Quality, ...]
    submitted_at: datetime
    reviewed_at: datetime | None
    accepted: bool | None
    mine: bool


class RolloutStatus(Value):
    runtime: Runtime
    policy: Trial
    pairs: tuple[PairStats, ...]
    qualified: tuple[Source, ...]
    events: tuple[Event, ...]
    evaluations: tuple[EvidenceRecord, ...]


class StopPublication(Value):
    plan_id: Identifier
    expected_catalog: Identifier


class Stopped(Value):
    revision: Identifier
    recalculations: int
