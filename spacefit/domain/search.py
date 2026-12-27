from typing import Literal, Self

from pydantic import Field, model_validator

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


class SearchBatch(Value):
    workset: tuple[tuple[Identifier, tuple[Identifier, ...]], ...]
    done: frozenset[Identifier] = frozenset()
    verified: bool = False
    elapsed_ms: int = 0
    cache_hits: int = 0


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
    kind: Literal["wall", "dimension", "door", "window", "unknown"] = "unknown"
    wall_id: Identifier | None = None
    hinge: Literal["start", "end"] | None = None


class Label(Value):
    id: Identifier
    text: Name
    center: tuple[float, float]
    line_ids: tuple[Identifier, ...] = Field(max_length=8)
    confidence: float = Field(ge=0, le=1)
    unit: Literal["mm", "cm", "m"] | None = None


class Extraction(Value):
    width_px: int = Field(gt=0, le=4096)
    height_px: int = Field(gt=0, le=4096)
    lines: tuple[PixelLine, ...] = Field(max_length=512)
    openings: tuple[PixelLine, ...] = Field(max_length=128)
    labels: tuple[Label, ...] = Field(max_length=128)
    rooms: tuple[tuple[tuple[float, float], ...], ...] = Field(default=(), max_length=32)
    transitions: tuple[tuple[int, int, Identifier], ...] = Field(default=(), max_length=128)
    perspective: bool = False
    version: Name
    method: Name
    warnings: tuple[Name, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def references(self) -> Self:
        segments = self.lines + self.openings
        keys = {line.id for line in self.lines}
        if len({s.id for s in segments}) != len(segments) or len(
            {v.id for v in self.labels}
        ) != len(self.labels):
            raise ValueError("Повтор объекта")
        if any(set(label.line_ids) - keys for label in self.labels):
            raise ValueError("Подпись указывает на неизвестную линию")
        if any(line.wall_id and line.wall_id not in keys for line in self.openings):
            raise ValueError("Проём указывает на неизвестную стену")
        if any(line.start == line.end for line in segments):
            raise ValueError("Пустой отрезок")
        if any(not 4 <= len(room) <= 128 or room[0] != room[-1] for room in self.rooms):
            raise ValueError("Проверьте контуры")
        points = [p for line in segments for p in (line.start, line.end)]
        points.extend(label.center for label in self.labels)
        points.extend(point for room in self.rooms for point in room)
        if any(not 0 <= x <= self.width_px or not 0 <= y <= self.height_px for x, y in points):
            raise ValueError("Координата вне изображения")
        openings = {line.id for line in self.openings}
        if any(
            not 0 <= a < b < len(self.rooms) or key not in openings
            for a, b, key in self.transitions
        ):
            raise ValueError("Недопустимый переход")
        return self
