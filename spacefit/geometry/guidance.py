from dataclasses import dataclass

import shapely
from shapely import LineString, Polygon, box
from shapely.errors import GEOSException

from spacefit.domain.model import Item
from spacefit.domain.search import Problem
from spacefit.geometry.route import EPSILON, Corridor, sweep


@dataclass(frozen=True)
class Envelope:
    width: int
    height: int
    offset_x: int
    offset_y: int
    body_width: int
    body_height: int

    @classmethod
    def for_angle(cls, item: Item, angle: int) -> "Envelope":
        full = item.depth_mm + item.front_mm
        if angle in (90, 270):
            return cls(
                full,
                item.width_mm,
                item.front_mm if angle == 270 else 0,
                0,
                item.depth_mm,
                item.width_mm,
            )
        return cls(
            item.width_mm, full, 0, item.front_mm if angle == 0 else 0, item.width_mm, item.depth_mm
        )


def pinned(items: tuple[Item, ...]) -> list[Polygon]:
    occupied = []
    for item in items:
        if item.fixed:
            shape = Envelope.for_angle(item, item.fixed.angle)
            x, y = item.fixed.x - shape.offset_x, item.fixed.y - shape.offset_y
            occupied.append(box(x, y, x + shape.width, y + shape.height))
    return occupied


@dataclass(frozen=True)
class Guidance:
    obstacles: tuple[Polygon, ...]
    line: LineString | None
    radius: float

    @classmethod
    def build(cls, problem: Problem) -> "Guidance":
        plan, requirement = problem.plan, problem.route
        doors = {door.id: door for door in plan.doors}
        swings = [sweep(door) for door in plan.doors if door.swing]
        obstacles = [Polygon(obstacle.outline) for obstacle in plan.obstacles]
        avoid = tuple([*obstacles, *(sector for sector, _ in swings)])
        origin, target = doors.get(requirement.origin), doors.get(requirement.target)
        if not origin or not target or not plan.rooms:
            return cls(avoid, None, 0)
        try:
            corridor = Corridor.build(
                plan,
                origin,
                target,
                obstacles + pinned(problem.furniture.items),
                [leaf for _, leaf in swings],
            )
            path = corridor.path(requirement.width_mm, plan.tolerance_mm)
        except GEOSException:
            return cls(avoid, None, 0)
        radius = requirement.width_mm / 2 + plan.tolerance_mm
        return cls(avoid, LineString(path) if path else None, radius)

    def filter(
        self,
        room: Polygon,
        grid: list[tuple[int, int]],
        shape: Envelope,
        margin: int,
    ) -> list[tuple[int, int, bool]]:
        if not grid:
            return []
        xs, ys = zip(*grid, strict=True)
        zones = shapely.box(xs, ys, [x + shape.width for x in xs], [y + shape.height for y in ys])
        shapely.prepare(room)
        valid = shapely.covers(room, zones)
        if margin and not room.equals(room.envelope):
            bodies = shapely.box(
                [x + shape.offset_x for x in xs],
                [y + shape.offset_y for y in ys],
                [x + shape.offset_x + shape.body_width for x in xs],
                [y + shape.offset_y + shape.body_height for y in ys],
            )
            valid &= shapely.distance(room.boundary, bodies) + EPSILON >= margin
        for obstacle in self.obstacles:
            valid &= ~shapely.relate_pattern(zones, obstacle, "T********")
        clear = valid
        if self.line is not None:
            clear = shapely.distance(self.line, zones) + EPSILON >= self.radius
        return [(x, y, bool(clear[i])) for i, (x, y) in enumerate(grid) if valid[i]]
