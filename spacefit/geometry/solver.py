from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations, product
from time import monotonic

from ortools.sat.python import cp_model
from shapely import LineString, Point, Polygon, box

from spacefit.domain.model import Item, Placement
from spacefit.domain.search import Candidate, Problem


@dataclass(frozen=True)
class Option:
    placement: Placement
    x: int
    y: int
    width: int
    height: int
    score: int


def anchors(lo: int, hi: int, size: int, step: int) -> list[int]:
    if lo > hi:
        return []
    middle = (lo + hi) // 2
    points = [lo, hi, middle, middle - size // 2 - 75, middle + size // 2 + 75]
    points.extend(range(lo, hi, max(step, (hi - lo) // 12)))
    return list(dict.fromkeys(x for x in points if lo <= x <= hi))


class CandidateGenerator:
    def options(self, p: Problem, item: Item, deadline: float) -> list[Option]:
        deep = deadline - monotonic() > 4
        weights = {pref.goal: pref.weight for pref in p.preferences}
        windows = [LineString([w.start, w.end]) for w in p.plan.windows]
        obstacles = [Polygon(o.outline) for o in p.plan.obstacles]
        variants = []
        for room in p.plan.rooms:
            if item.allowed_rooms and room.id not in item.allowed_rooms:
                continue
            room_poly = Polygon(room.outline)
            x0, y0, x1, y1 = map(int, room_poly.bounds)
            for rotation in item.rotations:
                if item.fixed and (item.fixed.room_id != room.id or item.fixed.angle != rotation):
                    continue
                across = rotation in (90, 270)
                w, h = (
                    (item.depth_mm + item.front_mm, item.width_mm)
                    if across
                    else (item.width_mm, item.depth_mm + item.front_mm)
                )
                dx = item.front_mm if rotation == 270 else 0
                dy = item.front_mm if rotation == 0 else 0
                m = item.margin_mm
                step = 200 if deep else 500
                xs = anchors(x0 + m, x1 - w - m, w, step)
                ys = anchors(y0 + m, y1 - h - m, h, step)
                if item.fixed:
                    xs, ys = [item.fixed.x - dx], [item.fixed.y - dy]
                choices = []
                for x, y in product(xs, ys):
                    if monotonic() >= deadline:
                        return []
                    zone = box(x, y, x + w, y + h)
                    if not item.fixed and (
                        not room_poly.covers(zone)
                        or any(zone.intersection(obs).area > 0 for obs in obstacles)
                    ):
                        continue
                    cx, cy = x + w // 2, y + h // 2
                    distance = abs(cx - (x0 + x1) // 2) + abs(cy - (y0 + y1) // 2)
                    preference = distance * weights.get("free_center", 0)
                    if item.kind == "desk" and windows:
                        points = [(cx, y + h), (x, cy), (cx, y), (x + w, cy)]
                        back = Point(points[rotation // 90])
                        preference -= round(
                            min(window.distance(back) for window in windows)
                        ) * weights.get("desks_near_window", 0)
                    centered = abs(cx - (x0 + x1) // 2)
                    if item.kind == "desk":
                        centered = abs(centered - (w // 2 + 75))
                    wall = y1 - y - h if item.kind == "desk" else y - y0
                    tie = -centered - 4 * wall
                    pos = Placement(
                        item_id=item.id, room_id=room.id, x=x + dx, y=y + dy, angle=rotation
                    )
                    choices.append(Option(pos, x, y, w, h, preference * 100000000 + tie))
                choices.sort(key=lambda c: -c.score)
                if choices:
                    variants.append(choices)
        result = []
        for i in range(max(map(len, variants), default=0)):
            for group in variants:
                if i < len(group):
                    result.append(group[i])
                    if len(result) >= (176 if deep else 48):
                        return result
        return result


class CpSatSolver:
    version = "1.0.0"

    def __init__(self):
        self.generator = CandidateGenerator()

    def propose(self, problem: Problem, deadline: float) -> Iterator[Candidate]:
        if monotonic() >= deadline:
            return
        items = problem.furniture.items
        if all(item.fixed for item in items):
            yield Candidate(
                positions=tuple(
                    Placement(item_id=item.id, **item.fixed.model_dump())
                    for item in items
                    if item.fixed
                )
            )
            return
        model = cp_model.CpModel()
        choices = []
        x_intervals = []
        y_intervals = []
        objective = []
        workstations = []
        for item in items:
            variants = self.generator.options(problem, item, deadline)
            if not variants:
                return
            flags = [model.new_bool_var(f"{item.id}_{i}") for i in range(len(variants))]
            model.add_exactly_one(flags)
            choices.append((variants, flags))
            for variant, flag in zip(variants, flags, strict=True):
                x_intervals.append(
                    model.new_optional_fixed_size_interval_var(variant.x, variant.width, flag, "")
                )
                y_intervals.append(
                    model.new_optional_fixed_size_interval_var(variant.y, variant.height, flag, "")
                )
                objective.append(flag * variant.score)
            if item.kind == "desk":
                x_center = sum(
                    flag * (v.x + v.width // 2) for v, flag in zip(variants, flags, strict=True)
                )
                y_center = sum(
                    flag * (v.y + v.height // 2) for v, flag in zip(variants, flags, strict=True)
                )
                workstations.append((x_center, y_center))
        model.add_no_overlap_2d(x_intervals, y_intervals)
        separate = next((x.weight for x in problem.preferences if x.goal == "separate_desks"), 0)
        if separate:
            for a, b in combinations(workstations, 2):
                for left, right in zip(a, b, strict=True):
                    delta = model.new_int_var(0, 100000, "distance")
                    model.add_abs_equality(delta, left - right)
                    objective.append(delta * (separate * 100000000))
        model.maximize(sum(objective))
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 7
        while monotonic() < deadline:
            solver.parameters.max_time_in_seconds = max(0.0, deadline - monotonic())
            status = solver.solve(model)
            if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                return
            selected = []
            positions = []
            for options, flags in choices:
                index = next(i for i, flag in enumerate(flags) if solver.boolean_value(flag))
                selected.append(flags[index])
                positions.append(options[index].placement)
            yield Candidate(positions=tuple(positions), score=round(solver.objective_value))
            model.add(sum(selected) <= len(selected) - 1)
