from collections import deque
from dataclasses import dataclass
from math import atan2, ceil, cos, dist, floor, hypot, pi, radians, sin

from shapely import (
    LineString,
    Point,
    Polygon,
    constrained_delaunay_triangles,
    get_parts,
    unary_union,
)
from shapely.geometry.base import BaseGeometry

from spacefit.domain.model import Door, PlanRevision
from spacefit.domain.model import Point as Coordinate

XY = tuple[float, float]
EPSILON = 0.00001


def sweep(door: Door) -> tuple[Polygon, LineString]:
    x, y = door.start
    length = dist(door.start, door.end)
    base = atan2(door.end[1] - y, door.end[0] - x)
    angle = radians(door.angle) * door.swing
    steps = ceil(abs(angle) / (pi / 90))
    step = angle / steps
    radius = length / cos(step / 2)
    arc = [
        (x + radius * cos(base + (i + 0.5) * step), y + radius * sin(base + (i + 0.5) * step))
        for i in range(steps)
    ]
    tip = (x + length * cos(base + angle), y + length * sin(base + angle))
    return Polygon([door.start, door.end, *arc, tip]), LineString([door.start, tip])


def line(door: Door) -> LineString:
    return LineString([door.start, door.end])


def portal(shell: BaseGeometry, door: Door) -> tuple[Point, Polygon]:
    a, b = door.start, door.end
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = hypot(dx, dy)
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    nx, ny = dy / length, -dx / length
    outer = shell.boundary.covers(line(door))
    if not outer:
        return Point(mx, my), Polygon()
    if shell.contains(Point(mx + nx * 0.1, my + ny * 0.1)):
        nx, ny = -nx, -ny
    reach = length * 1.25
    extension = Polygon(
        [a, b, (b[0] + nx * reach, b[1] + ny * reach), (a[0] + nx * reach, a[1] + ny * reach)]
    )
    if extension.intersection(shell).area > EPSILON:
        return Point(mx, my), Polygon()
    return Point(mx + nx * reach / 2, my + ny * reach / 2), extension


def polyline(polygon: Polygon, start: Point, end: Point) -> list[XY]:
    start_xy, end_xy = start.coords[0], end.coords[0]
    if polygon.covers(LineString([start, end])):
        return [start_xy, end_xy]
    triangles = list(get_parts(constrained_delaunay_triangles(polygon)))
    neighbors: list[list[tuple[int, XY]]] = [[] for _ in triangles]
    edges: dict[tuple[XY, XY], int] = {}
    first = last = None
    for i, triangle in enumerate(triangles):
        if triangle.covers(start):
            first = i
        if triangle.covers(end):
            last = i
        points = list(triangle.exterior.coords)
        for a, b in zip(points[:-1], points[1:], strict=True):
            edge = (min(a, b), max(a, b))
            other = edges.get(edge)
            if other is None:
                edges[edge] = i
            else:
                center = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                neighbors[i].append((other, center))
                neighbors[other].append((i, center))
    if first is None or last is None:
        return []
    parents = {first: (first, start_xy)}
    queue = deque([first])
    while queue and last not in parents:
        i = queue.popleft()
        for other, center in neighbors[i]:
            if other not in parents:
                parents[other] = (i, center)
                queue.append(other)
    if last not in parents:
        return []
    raw = [end_xy]
    cursor = last
    while cursor != first:
        cursor, center = parents[cursor]
        raw.append(center)
    raw.append(start_xy)
    raw.reverse()
    path = [start_xy]
    index = 0
    while index < len(raw) - 1:
        target = len(raw) - 1
        while target > index + 1 and not polygon.covers(LineString([raw[index], raw[target]])):
            target -= 1
        path.append(raw[target])
        index = target
    return path


@dataclass(frozen=True)
class Corridor:
    free: BaseGeometry
    walls: BaseGeometry
    start: Point
    end: Point
    limit: int

    @classmethod
    def build(
        cls,
        plan: PlanRevision,
        start: Door,
        end: Door,
        occupied: list[Polygon],
        leaves: list[LineString],
    ) -> "Corridor":
        rooms = [Polygon(r.outline) for r in plan.rooms]
        shell = unary_union(rooms)
        partitions = unary_union([r.boundary for r in rooms]).difference(shell.boundary)
        openings = unary_union([line(d) for d in plan.doors])
        walls = unary_union([partitions.difference(openings), *leaves])
        a, entry = portal(shell, start)
        b, exit_zone = portal(shell, end)
        if entry.intersection(exit_zone).area > EPSILON:
            entry = exit_zone = Polygon()
        free = unary_union([shell, entry, exit_zone]).difference(unary_union(occupied))
        maximum = floor(min(line(start).length, line(end).length, 100_000))
        return cls(free, walls, a, b, maximum)

    def connected(self, radius: float, *, optimistic: bool = False) -> Polygon | None:
        r = max(0.0, radius - EPSILON)
        join = "round" if optimistic else "mitre"
        eroded = self.free.buffer(-r, join_style=join)
        if not self.walls.is_empty:
            eroded = eroded.difference(
                self.walls.buffer(r, cap_style="round" if optimistic else "square", join_style=join)
            )
        for part in get_parts(eroded):
            if isinstance(part, Polygon) and part.covers(self.start) and part.covers(self.end):
                return part
        return None

    def maximum(self, error: int) -> int:
        lo, hi = 0, max(0, self.limit - 2 * error)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.connected(mid / 2 + error) is None:
                hi = mid - 1
            else:
                lo = mid
        return lo

    def path(self, width: int, error: int) -> tuple[Coordinate, ...]:
        radius = width / 2 + error
        for extra in (1, 0):
            region = self.connected(radius + extra)
            if region is None:
                continue
            points = polyline(region, self.start, self.end)
            rounded = tuple((round(x), round(y)) for x, y in points)
            if len(rounded) < 2:
                continue
            track = LineString(rounded)
            if not self.free.covers(track) or track.distance(self.free.boundary) + EPSILON < radius:
                continue
            if self.walls.is_empty or track.distance(self.walls) + EPSILON >= radius:
                return rounded
        return ()
