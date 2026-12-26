from math import dist

from shapely import Polygon

from spacefit.domain.model import Violation
from spacefit.domain.search import Problem


def impossible(problem: Problem) -> Violation | None:
    plan = problem.plan
    required = sum(i.width_mm * (i.depth_mm + i.front_mm) for i in problem.furniture.items)
    if required > sum(Polygon(room.outline).area for room in plan.rooms):
        return Violation(
            code="area", message="Сумма площадей мебели и зон использования больше площади комнат."
        )
    for item in problem.furniture.items:
        allowed = [
            room for room in plan.rooms if not item.allowed_rooms or room.id in item.allowed_rooms
        ]
        fits = False
        for room in allowed:
            x, y, right, top = Polygon(room.outline).bounds
            for angle in item.rotations:
                w, h = item.width_mm, item.depth_mm + item.front_mm
                if angle in (90, 270):
                    w, h = h, w
                if w <= right - x and h <= top - y:
                    fits = True
        if not fits:
            return Violation(
                code="bounds",
                message=f"{item.name} не помещается по габаритам ни в одну разрешённую комнату.",
                objects=(item.id,),
            )
    for door in plan.doors:
        if (
            door.id in {problem.route.origin, problem.route.target}
            and dist(door.start, door.end) < problem.route.width_mm
        ):
            return Violation(
                code="narrow_door",
                message=f"Проём {door.id} уже требуемого прохода.",
                objects=(door.id,),
            )
    return None
