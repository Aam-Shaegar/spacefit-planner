from collections.abc import Iterator
from dataclasses import dataclass
from itertools import combinations, product, zip_longest
from time import monotonic

import shapely
from ortools.sat.python import cp_model
from shapely import LineString, Polygon

from spacefit.domain.model import Item, Placement
from spacefit.domain.search import Candidate, Problem
from spacefit.geometry.guidance import Envelope, Guidance


@dataclass(frozen=True)
class Option:
    placement: Placement
    x: int
    y: int
    width: int
    height: int
    score: int
    clear: bool


def anchors(lo: int, hi: int, size: int, step: int) -> list[int]:
    if lo > hi:
        return []
    middle = (lo + hi) // 2
    points = [lo, hi, middle, middle - size // 2 - 75, middle + size // 2 + 75]
    points.extend(range(lo, hi, max(step, (hi - lo) // 12)))
    return list(dict.fromkeys(x for x in points if lo <= x <= hi))


class CandidateGenerator:
    def options(self, p: Problem, item: Item, guide: Guidance, deadline: float) -> list[Option]:
        deep = deadline - monotonic() > 4
        weights = {pref.goal: pref.weight for pref in p.preferences}
        window_weight = weights.get("desks_near_window", 0) if item.kind == "desk" else 0
        windows = (
            [LineString([w.start, w.end]) for w in p.plan.windows]
            if window_weight or item.kind == "closet"
            else []
        )
        variants = []
        for room in p.plan.rooms:
            if item.allowed_rooms and room.id not in item.allowed_rooms:
                continue
            room_poly = Polygon(room.outline)
            x0, y0, x1, y1 = map(int, room_poly.bounds)
            for rotation in item.rotations:
                if monotonic() >= deadline:
                    return []
                if item.fixed and (item.fixed.room_id != room.id or item.fixed.angle != rotation):
                    continue
                shape = Envelope.for_angle(item, rotation)
                w, h = shape.width, shape.height
                dx, dy = shape.offset_x, shape.offset_y
                m = item.margin_mm
                step = 200 if deep else 500
                if item.fixed:
                    points = [(item.fixed.x - dx, item.fixed.y - dy, True)]
                else:
                    xs = anchors(x0 + m, x1 - w - m, w, step)
                    ys = anchors(y0 + m, y1 - h - m, h, step)
                    points = guide.filter(room_poly, list(product(xs, ys)), shape, m)
                if not points:
                    continue
                distances = [0] * len(points)
                if windows and item.kind == "closet":
                    bodies = shapely.box(
                        [x + dx for x, _, _ in points],
                        [y + dy for _, y, _ in points],
                        [x + dx + shape.body_width for x, _, _ in points],
                        [y + dy + shape.body_height for _, y, _ in points],
                    )
                    distances = [
                        round(float(d))
                        for d in shapely.distance(bodies, shapely.union_all(windows))
                    ]
                elif windows:
                    back_x, back_y = ((w // 2, h), (0, h // 2), (w // 2, 0), (w, h // 2))[
                        rotation // 90
                    ]
                    backs = shapely.points([(x + back_x, y + back_y) for x, y, _ in points])
                    distances = [
                        round(float(d)) for d in shapely.distance(backs, shapely.union_all(windows))
                    ]
                choices = []
                for (x, y, clear), nearest in zip(points, distances, strict=True):
                    cx, cy = x + w // 2, y + h // 2
                    distance = abs(cx - (x0 + x1) // 2) + abs(cy - (y0 + y1) // 2)
                    preference = distance * weights.get("free_center", 0) - nearest * window_weight
                    centered = abs(cx - (x0 + x1) // 2)
                    if item.kind == "desk":
                        centered = abs(centered - (w // 2 + 75))
                    wall = y1 - y - h if item.kind == "desk" else y - y0
                    if item.front_mm:
                        wall = (y1 - y - h, x - x0, y - y0, x1 - x - w)[rotation // 90]
                    tie = -centered - 4 * wall
                    if windows and item.kind == "closet" and nearest < m + 100:
                        tie -= 2_000_000
                    pos = Placement(
                        item_id=item.id, room_id=room.id, x=x + dx, y=y + dy, angle=rotation
                    )
                    choices.append(Option(pos, x, y, w, h, preference * 100000000 + tie, clear))
                choices.sort(key=lambda c: -c.score)
                variants.append(choices)
        return shortlist(variants, 176 if deep else 48)


def shortlist(variants: list[list[Option]], limit: int) -> list[Option]:
    ranked = [choice for row in zip_longest(*variants) for choice in row if choice is not None]
    guided = [
        choice
        for row in zip_longest(*([v for v in group if v.clear] for group in variants))
        for choice in row
        if choice is not None
    ]
    return list(dict.fromkeys([*guided[: limit * 3 // 4], *ranked[:limit]]))[:limit]


class CpSatSolver:
    version = "1.1.0"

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
        guide = Guidance.build(problem)
        restricted = model.new_bool_var("reserve_path")
        choices = []
        x_intervals = []
        y_intervals = []
        objective = []
        workstations = []
        for item in items:
            variants = self.generator.options(problem, item, guide, deadline)
            if not variants:
                return
            flags = [model.new_bool_var(f"{item.id}_{i}") for i in range(len(variants))]
            model.add_exactly_one(flags)
            choices.append((variants, flags))
            for variant, flag in zip(variants, flags, strict=True):
                if not variant.clear:
                    model.add(flag == 0).only_enforce_if(restricted)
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
                    delta = model.new_int_var(0, 400000, "distance")
                    model.add_abs_equality(delta, left - right)
                    objective.append(delta * (separate * 100000000))
        model.maximize(sum(objective))
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = 7
        guided = guide.line is not None and all(
            any(v.clear for v in options) for options, _ in choices
        )
        attempts = 0
        while monotonic() < deadline:
            model.clear_assumptions()
            if guided and attempts < 3:
                model.add_assumption(restricted)
            else:
                guided = False
                model.add_assumption(restricted.Not())
            solver.parameters.max_time_in_seconds = max(0.0, deadline - monotonic())
            if guided:
                solver.parameters.max_time_in_seconds *= 0.6
            status = solver.solve(model)
            if guided and status in (cp_model.INFEASIBLE, cp_model.UNKNOWN):
                guided = False
                continue
            if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                return
            attempts += 1
            selected = []
            positions = []
            for options, flags in choices:
                index = next(i for i, flag in enumerate(flags) if solver.boolean_value(flag))
                selected.append(flags[index])
                positions.append(options[index].placement)
            yield Candidate(positions=tuple(positions), score=round(solver.objective_value))
            model.add(sum(selected) <= len(selected) - 1)
