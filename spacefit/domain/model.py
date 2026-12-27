from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel
from shapely import LineString, Polygon

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Name = Annotated[str, Field(min_length=1, max_length=128)]
Length = Annotated[int, Field(gt=0, le=100_000, strict=True)]
Offset = Annotated[int, Field(ge=0, le=100_000, strict=True)]
Coordinate = Annotated[int, Field(ge=-200_000, le=200_000, strict=True)]
Point = tuple[Coordinate, Coordinate]
Angle = Literal[0, 90, 180, 270]


class Value(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        alias_generator=to_camel,
        populate_by_name=True,
        validate_default=True,
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class Status(StrEnum):
    VERIFIED = "verified"
    MEASURE = "needs_measurement"
    CONFLICT = "conflict"
    UNRESOLVED = "unresolved"


class Clearance(Value):
    nominal: Offset
    first_error_mm: Offset
    second_error_mm: Offset

    def lower_bound(self) -> int:
        return max(0, self.nominal - self.first_error_mm - self.second_error_mm)

    def needs_measurement(self, minimum: int) -> bool:
        return self.lower_bound() < minimum <= self.nominal


class Region(Value):
    id: Identifier
    outline: tuple[Point, ...] = Field(min_length=4, max_length=128)

    @model_validator(mode="after")
    def closed_simple_polygon(self) -> Self:
        if self.outline[0] != self.outline[-1]:
            raise ValueError("Замкните контур")
        if len(set(self.outline)) != len(self.outline) - 1:
            raise ValueError("Лишняя повторная вершина")
        polygon = Polygon(self.outline)
        if not polygon.is_valid or polygon.area == 0:
            raise ValueError("Контур пересекает себя или имеет нулевую площадь")
        return self


class Room(Region):
    name: Name


class Obstacle(Region):
    kind: Literal["column", "cabinet", "radiator", "forbidden"]


class Segment(Value):
    id: Identifier
    start: Point
    end: Point

    @model_validator(mode="after")
    def different_ends(self) -> Self:
        if self.start == self.end:
            raise ValueError("Укажите две разные точки")
        return self


class Door(Segment):
    swing: Literal[-1, 0, 1]
    angle: Annotated[int, Field(ge=1, le=180, strict=True)] = 90


class Calibration(Value):
    x_mm_px: float = Field(gt=0)
    y_mm_px: float = Field(gt=0)
    origin_px: tuple[float, float]
    rotation: Angle = 0


class PlanRevision(Value):
    id: Identifier
    type_id: Identifier
    title: Name
    rooms: tuple[Room, ...] = Field(max_length=32)
    doors: tuple[Door, ...] = Field(default=(), max_length=96)
    windows: tuple[Segment, ...] = Field(default=(), max_length=96)
    obstacles: tuple[Obstacle, ...] = Field(default=(), max_length=128)
    tolerance_mm: Offset = 25
    checked: bool = False
    source: Literal["synthetic", "partner", "scan", "manual", "pdf", "photo"] = "manual"
    extractor: Name = "manual"
    calibration: Calibration | None = None
    reviewed_by: Identifier | None = None

    @model_validator(mode="after")
    def topology(self) -> Self:
        objects = self.rooms + self.doors + self.windows + self.obstacles
        if len({obj.id for obj in objects}) != len(objects):
            raise ValueError("У каждого объекта должен быть свой идентификатор")
        if self.checked and (not self.rooms or not self.reviewed_by):
            raise ValueError("Для подтверждения нужны обмер и автор проверки")
        if self.checked and self.source in {"scan", "pdf", "photo"} and self.calibration is None:
            raise ValueError("Проверьте масштаб по двум осям")
        polygons = [Polygon(r.outline) for r in self.rooms]
        for i, room in enumerate(polygons):
            if room.bounds[0] < 0 or room.bounds[1] < 0 or max(room.bounds) > 100_000:
                raise ValueError("Контур за пределами рабочего поля 100 × 100 м")
            if any(room.intersection(other).area > 0 for other in polygons[:i]):
                raise ValueError("Внутренние контуры комнат перекрываются")
        if self.checked:
            segments: list[LineString] = []
            for opening in self.doors + self.windows:
                line = LineString([opening.start, opening.end])
                if not any(poly.boundary.covers(line) for poly in polygons):
                    raise ValueError(f"Проверьте привязку проёма {opening.id} к стене")
                if any(line.intersection(prev).length for prev in segments):
                    raise ValueError("Проёмы перекрываются")
                segments.append(line)
            for obj in self.obstacles:
                if not any(room.covers(Polygon(obj.outline)) for room in polygons):
                    raise ValueError(f"Объект {obj.id} вне комнаты")
        return self


class Position(Value):
    room_id: Identifier
    x: Coordinate
    y: Coordinate
    angle: Angle = 0


class Placement(Position):
    item_id: Identifier


class Item(Value):
    id: Identifier
    name: Name
    kind: Literal["sofa", "desk", "bed", "closet", "table", "other"]
    width_mm: Length
    depth_mm: Length
    front_mm: Offset = 0
    margin_mm: Offset = 50
    allowed_rooms: tuple[Identifier, ...] = Field(default=(), max_length=32)
    rotations: tuple[Angle, ...] = Field(default=(0,), min_length=1, max_length=4)
    fixed: Position | None = None

    @model_validator(mode="after")
    def consistent_pin(self) -> Self:
        if self.fixed:
            if self.fixed.angle not in self.rotations:
                raise ValueError("Запрещённый поворот закреплённого предмета")
            if self.allowed_rooms and self.fixed.room_id not in self.allowed_rooms:
                raise ValueError("Предмет закреплён в запрещённой комнате")
        return self


class FurnitureRevision(Value):
    id: Identifier
    items: tuple[Item, ...] = Field(min_length=1, max_length=24)
    parent_id: Identifier | None = None

    @model_validator(mode="after")
    def unique_items(self) -> Self:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("Для каждого экземпляра нужен уникальный идентификатор")
        if self.parent_id == self.id:
            raise ValueError("Изменения требуют новой версии")
        return self

    def replace_item(self, item: Item, revision: str) -> Self:
        if not any(old.id == item.id for old in self.items):
            raise ValueError("Такого предмета нет")
        items = tuple(item if old.id == item.id else old for old in self.items)
        return type(self)(id=revision, items=items, parent_id=self.id)


class RouteRequirement(Value):
    origin: Identifier = Field(alias="from")
    target: Identifier = Field(alias="to")
    width_mm: Length

    @model_validator(mode="after")
    def distinct_endpoints(self) -> Self:
        if self.origin == self.target:
            raise ValueError("Выберите разные проёмы")
        return self


class Preference(Value):
    goal: Literal["desks_near_window", "separate_desks", "free_center"]
    weight: Annotated[int, Field(ge=0, le=10, strict=True)]


class Violation(Value):
    code: Identifier
    message: str
    objects: tuple[Identifier, ...] = ()


class Width(Value):
    nominal: Offset
    lower_bound: Offset

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.lower_bound > self.nominal:
            raise ValueError("Нижняя граница больше номинала")
        return self


class Layout(Value):
    plan_revision: Identifier
    furniture_revision: Identifier
    status: Status
    positions: tuple[Placement, ...] = ()
    clearance_mm: Width | None = None
    trajectory: tuple[Point, ...] = ()
    violations: tuple[Violation, ...] = ()

    @model_validator(mode="after")
    def evidence(self) -> Self:
        if self.status == Status.VERIFIED and (
            self.violations
            or not self.positions
            or not self.clearance_mm
            or len(self.trajectory) < 2
        ):
            raise ValueError("Для подтверждения нужна проверенная траектория")
        if self.status != Status.VERIFIED and not self.violations:
            raise ValueError("Нужна причина результата")
        return self
