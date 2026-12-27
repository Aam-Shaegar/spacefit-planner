from itertools import combinations, pairwise, product

from shapely import Polygon, box
from shapely.affinity import rotate, translate
from shapely.errors import GEOSException

from spacefit.domain.model import Item, Layout, Placement, Status, Violation, Width
from spacefit.domain.model import Point as Coordinate
from spacefit.domain.search import Candidate, Problem
from spacefit.geometry.route import Corridor, sweep
from spacefit.service.errors import Unavailable


def footprints(item: Item, position: Placement) -> tuple[Polygon, Polygon]:
    body = box(0, 0, item.width_mm, item.depth_mm)
    envelope = box(0, -item.front_mm, item.width_mm, item.depth_mm)
    turned = rotate(body, position.angle, origin=(0, 0))
    zone = rotate(envelope, position.angle, origin=(0, 0))
    dx, dy = position.x - turned.bounds[0], position.y - turned.bounds[1]
    return translate(turned, dx, dy), translate(zone, dx, dy)


def wall_clearance(outline: tuple[Coordinate, ...], body: Polygon, margin: int) -> bool:
    if margin == 0:
        return True
    left, bottom, right, top = map(round, body.bounds)
    corners = tuple(product((left, right), (bottom, top)))
    square = margin * margin
    for (x, y), (end_x, end_y) in pairwise(outline):
        gap_x = max(left - x, 0, x - right)
        gap_y = max(bottom - y, 0, y - top)
        if gap_x * gap_x + gap_y * gap_y < square:
            return False
        dx, dy = end_x - x, end_y - y
        length_squared = dx * dx + dy * dy
        for cx, cy in corners:
            projection = (cx - x) * dx + (cy - y) * dy
            if 0 < projection < length_squared:
                cross = (cx - x) * dy - (cy - y) * dx
                if cross * cross < square * length_squared:
                    return False
    return True


class PolygonValidator:
    version = "1.0.1"

    def check(self, problem: Problem, candidate: Candidate) -> Layout:
        try:
            return self._validate(problem, candidate)
        except GEOSException as exc:
            raise Unavailable("Не удалось проверить контур") from exc

    def _validate(self, p: Problem, c: Candidate) -> Layout:
        plan = p.plan

        def result(
            status: Status, issues: list[Violation], width: Width | None = None, track: tuple = ()
        ) -> Layout:
            return Layout(
                plan_revision=plan.id,
                furniture_revision=p.furniture.id,
                positions=c.positions,
                status=status,
                clearance_mm=width,
                trajectory=track,
                violations=tuple(issues),
            )

        doors = {door.id: door for door in plan.doors}
        start, end = doors.get(p.route.origin), doors.get(p.route.target)
        if not (plan.checked and plan.rooms and start and end):
            return result(
                Status.MEASURE,
                [Violation(code="portals", message="Подтвердите контуры, вход и выход.")],
            )
        items = {item.id: item for item in p.furniture.items}
        if len(c.positions) != len(items) or {pos.item_id for pos in c.positions} != set(items):
            return result(
                Status.UNRESOLVED, [Violation(code="set", message="Набор предметов неполон.")]
            )
        outlines = {r.id: r.outline for r in plan.rooms}
        rooms = {key: Polygon(points) for key, points in outlines.items()}
        obstacles = {o.id: Polygon(o.outline) for o in plan.obstacles}
        swings = {door.id: sweep(door) for door in plan.doors if door.swing}
        occupied = {}
        issues = []
        for pos in c.positions:
            item = items[pos.item_id]
            room = rooms.get(pos.room_id)
            if (
                room is None
                or (item.allowed_rooms and pos.room_id not in item.allowed_rooms)
                or pos.angle not in item.rotations
            ):
                issues.append(
                    Violation(
                        code="room",
                        message=f"{item.name} — запрещённая комната или поворот.",
                        objects=(item.id, pos.room_id),
                    )
                )
                continue
            if item.fixed and pos.model_dump(exclude={"item_id"}) != item.fixed.model_dump():
                issues.append(
                    Violation(
                        code="pin",
                        message=f"{item.name} смещён с закреплённой позиции.",
                        objects=(item.id,),
                    )
                )
            body, zone = footprints(item, pos)
            occupied[item.id] = zone
            if not room.covers(zone) or not wall_clearance(
                outlines[pos.room_id], body, item.margin_mm
            ):
                issues.append(
                    Violation(
                        code="wall",
                        message=f"{item.name} — нарушен отступ или граница комнаты.",
                        objects=(item.id, pos.room_id),
                    )
                )
            for key, obstacle in obstacles.items():
                if obstacle.intersection(zone).area > 0:
                    issues.append(
                        Violation(
                            code="obstacle",
                            message=f"{item.name} пересекает препятствие {key}.",
                            objects=(item.id, key),
                        )
                    )
            for key, (sector, _) in swings.items():
                if sector.intersection(zone).area > 0.00001:
                    issues.append(
                        Violation(
                            code="door",
                            message=f"{item.name} мешает открыванию двери {key}.",
                            objects=(item.id, key),
                        )
                    )
        for (a, one), (b, two) in combinations(occupied.items(), 2):
            if one.intersection(two).area > 0:
                issues.append(
                    Violation(
                        code="overlap",
                        message=f"Пересекаются зоны предметов «{items[a].name}» и «{items[b].name}».",
                        objects=(a, b),
                    )
                )
        if issues:
            return result(Status.CONFLICT, issues)
        corridor = Corridor.build(
            plan,
            start,
            end,
            [*obstacles.values(), *occupied.values()],
            [leaf for _, leaf in swings.values()],
        )
        nominal = corridor.maximum(0)
        lower = corridor.maximum(plan.tolerance_mm)
        width = Width(nominal=nominal, lower_bound=lower)
        goal = p.route.width_mm
        refs = (start.id, end.id)
        if nominal < goal:
            if corridor.connected(goal / 2, optimistic=True) is not None:
                return result(
                    Status.UNRESOLVED,
                    [
                        Violation(
                            code="corner",
                            message="Уточните форму препятствий в повороте прохода.",
                            objects=refs,
                        )
                    ],
                    width,
                )
            return result(
                Status.CONFLICT,
                [
                    Violation(
                        code="passage",
                        message=f"По этому маршруту доступно {nominal / 10:g} см из требуемых {goal / 10:g} см.",
                        objects=refs,
                    )
                ],
                width,
            )
        if lower < goal:
            return result(
                Status.MEASURE,
                [
                    Violation(
                        code="tolerance",
                        message=f"Гарантировано {lower / 10:g} см. Измерьте просвет или снимите фиксацию для нового поиска.",
                        objects=refs,
                    )
                ],
                width,
                corridor.path(goal, 0),
            )
        track = corridor.path(goal, plan.tolerance_mm)
        if not track:
            return result(
                Status.UNRESOLVED,
                [
                    Violation(
                        code="trajectory",
                        message="Не удалось подтвердить траекторию. Уточните контуры.",
                        objects=refs,
                    )
                ],
                width,
            )
        return result(Status.VERIFIED, [], width, track)
