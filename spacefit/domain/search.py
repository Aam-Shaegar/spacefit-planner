from typing import Literal

from pydantic import Field

from spacefit.domain.model import (
    FurnitureRevision,
    Identifier,
    Name,
    Placement,
    PlanRevision,
    Preference,
    RouteRequirement,
    Value,
)


class Scope(Value):
    org: Identifier
    project: Identifier
    actor: Identifier


class SearchQuery(Value):
    catalog_revision: Identifier
    furniture_revision: Identifier
    route: RouteRequirement
    preferences: tuple[Preference, ...] = Field(default=(), max_length=3)
    plan_revisions: tuple[Identifier, ...] = Field(default=(), max_length=20)
    city: Name | None = None
    rooms: int | None = Field(default=None, ge=0, le=20)
    max_price: int | None = Field(default=None, gt=0, le=10**12)
    complex_id: Identifier | None = None
    deep: bool = False


class Unit(Value):
    id: Identifier
    plan_revision: Identifier
    complex_id: Identifier
    building: Name
    city: Name
    rooms: int
    floor: int
    price: int
    stale: bool = False


class Problem(Value):
    plan: PlanRevision
    furniture: FurnitureRevision
    route: RouteRequirement
    preferences: tuple[Preference, ...] = ()


class Candidate(Value):
    positions: tuple[Placement, ...]
    score: int = 0


class Versions(Value):
    extractor: Name
    solver: Name
    validator: Name


class Job(Value):
    id: Identifier
    scope: Scope
    kind: Literal["search", "extract", "export", "crm", "purge", "import", "resync", "recheck"]
    payload: dict
    attempt: int
    lease: Identifier


class PixelLine(Value):
    id: Identifier
    start: tuple[float, float]
    end: tuple[float, float]
    confidence: float = Field(ge=0, le=1)


class Label(Value):
    id: Identifier
    text: Name
    center: tuple[float, float]
    line_ids: tuple[Identifier, ...]
    confidence: float = Field(ge=0, le=1)
    unit: Literal["mm", "cm", "m"] | None = None


class Extraction(Value):
    width_px: int = Field(gt=0)
    height_px: int = Field(gt=0)
    lines: tuple[PixelLine, ...]
    openings: tuple[PixelLine, ...]
    labels: tuple[Label, ...]
    rooms: tuple[tuple[tuple[float, float], ...], ...] = ()
    version: Name
    method: Name
    warnings: tuple[str, ...] = ()
