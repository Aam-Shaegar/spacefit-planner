from time import monotonic

import pytest
from shapely import LineString

from spacefit.domain.company import SearchDefaults
from spacefit.domain.model import Door, Obstacle, PlanRevision, Position, Preference, Status
from spacefit.domain.search import Candidate, Problem
from spacefit.example import passage, room_plan
from spacefit.geometry.solver import CpSatSolver
from spacefit.geometry.validator import PolygonValidator, footprints
from spacefit.service.placement import PlacementService


def flexible():
    defaults = SearchDefaults.model_validate(
        {
            "widthMm": 850,
            "items": [
                {"name": "Диван", "kind": "sofa", "widthMm": 2150, "depthMm": 920},
                {
                    "name": "Рабочий стол",
                    "kind": "desk",
                    "widthMm": 1200,
                    "depthMm": 650,
                    "frontMm": 700,
                },
                {"name": "Шкаф", "kind": "closet", "widthMm": 1150, "depthMm": 550, "frontMm": 550},
            ],
        }
    )
    return defaults.kit(1)


def request_for(plan, furniture=None):
    return Problem(
        plan=plan,
        furniture=furniture or flexible(),
        route=passage().model_copy(update={"width_mm": 850}),
        preferences=(Preference(goal="desks_near_window", weight=3),),
    )


def recheck(problem):
    engine = PlacementService(CpSatSolver(), PolygonValidator())
    result = engine.solve(problem, 1.25)
    assert result.status == Status.VERIFIED, (result.status, result.violations)
    assert result.clearance_mm is not None
    assert result.clearance_mm.lower_bound >= problem.route.width_mm
    track = LineString(result.trajectory)
    for position in result.positions:
        item = next(i for i in problem.furniture.items if i.id == position.item_id)
        assert (
            footprints(item, position)[1].distance(track) + 0.00001
            >= problem.route.width_mm / 2 + problem.plan.tolerance_mm
        )
    assert PolygonValidator().check(problem, Candidate(positions=result.positions)) == result
    return result


@pytest.mark.parametrize("width,height", [(4800, 3600), (5100, 4000), (5700, 4300)])
def test_flexible_set_preserves_access_to_both_doors(width, height):
    body = room_plan(width, height).model_dump()
    if width == 5100:
        body["rooms"][0]["outline"] = [
            (0, 0),
            (3950, 0),
            (3950, 620),
            (5100, 620),
            (5100, 4000),
            (0, 4000),
            (0, 0),
        ]
    if width == 5700:
        body["obstacles"] = [
            Obstacle(
                id="column",
                kind="column",
                outline=((550, 3470), (950, 3470), (950, 3870), (550, 3870), (550, 3470)),
            )
        ]
    recheck(request_for(PlanRevision.model_validate(body)))


def test_vertical_passage_and_right_angle():
    for target in (
        Door(id="balcony", start=(1650, 5200), end=(2850, 5200), swing=0),
        Door(id="balcony", start=(5000, 3500), end=(5000, 4700), swing=0),
    ):
        plan = room_plan(5000, 5200).model_copy(
            update={
                "doors": (Door(id="entrance", start=(1650, 0), end=(2850, 0), swing=0), target),
                "windows": (),
            }
        )
        recheck(request_for(plan))


def test_fixed_sofa_is_not_shifted_to_fit_a_straight_path():
    kit = flexible()
    fixed = Position(room_id="living", x=1450, y=900)
    sofa = kit.items[0].model_copy(update={"fixed": fixed})
    case = request_for(room_plan(6200, 5400), kit.replace_item(sofa, "pin"))
    result = recheck(case)
    assert result.positions[0].model_dump(exclude={"item_id"}) == fixed.model_dump()


def test_expired_budget_and_narrow_door_do_not_gain_confirmation():
    case = request_for(room_plan(5200, 4000))
    assert list(CpSatSolver().propose(case, monotonic() - 1)) == []
    engine = PlacementService(CpSatSolver(), PolygonValidator())
    assert engine.solve(case, 0).status == Status.UNRESOLVED
    route = case.route.model_copy(update={"width_mm": 1201})
    assert engine.solve(case.model_copy(update={"route": route}), 1.25).status == Status.CONFLICT


@pytest.mark.parametrize("width", [4900, 5150, 5925])
@pytest.mark.parametrize("gap", [49, 50, 51])
def test_wall_clearance_is_exact_at_integer_boundary(width, gap):
    kit = flexible()
    sofa = kit.items[0].model_copy(update={"fixed": Position(room_id="living", x=1275, y=gap)})
    case = request_for(room_plan(width, 3875), kit.model_copy(update={"items": (sofa,)}))
    answer = PlacementService(CpSatSolver(), PolygonValidator()).solve(case, 1)
    if gap < 50:
        assert answer.status == Status.CONFLICT
        assert answer.violations[0].code == "wall"
    else:
        assert answer.status == Status.VERIFIED


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_pin_envelope_matches_independent_rotation(angle):
    from spacefit.domain.model import Placement
    from spacefit.geometry.guidance import pinned

    desk = flexible().items[1]
    pin = Position(x=1500, y=2300, angle=angle, room_id="living")
    desk = desk.model_copy(update={"fixed": pin})
    zone = footprints(desk, Placement(item_id=desk.id, **pin.model_dump()))[1]
    assert pinned((desk,))[0].equals(zone)


def test_late_candidates_are_free_to_take_another_path():
    kit = flexible()
    case = request_for(room_plan(5200, 3700), kit.model_copy(update={"items": (kit.items[0],)}))
    track = LineString(((0, 1500), (5200, 1500)))
    seen = set()
    for c in CpSatSolver().propose(case, monotonic() + 1.25):
        assert c.positions not in seen
        seen.add(c.positions)
        zone = footprints(kit.items[0], c.positions[0])[1]
        if zone.distance(track) < 450:
            assert len(seen) > 3
            return
    pytest.fail("После первой серии не снято ограничение предварительного маршрута")


def test_exact_projection_of_corner_on_diagonal_and_reentrant_wall():
    from shapely import box

    from spacefit.geometry.validator import wall_clearance

    wall = ((0, 0), (4000, 3000), (0, 3000), (0, 0))
    assert wall_clearance(wall, box(900, 1000, 1000, 1100), 200)
    assert not wall_clearance(wall, box(900, 1000, 1001, 1100), 200)
    niche = ((0, 0), (3000, 0), (3000, 2000), (2000, 2000), (2000, 3000), (0, 3000), (0, 0))
    assert wall_clearance(niche, box(1300, 1200, 1700, 1600), 500)
    assert not wall_clearance(niche, box(1300, 1200, 1700, 1601), 500)


def test_largest_checked_shortfall_is_kept_for_measurement():
    from spacefit.domain.model import Placement
    from spacefit.example import home

    class Alternatives:
        version = "fixture"

        def propose(self, problem, deadline):
            for y in (95, 51, 75):
                yield Candidate(
                    positions=(
                        Placement(item_id="sofa", room_id="living", x=1150, y=y),
                        Placement(item_id="desk-1", room_id="living", x=975, y=2650),
                        Placement(item_id="desk-2", room_id="living", x=2325, y=2650),
                    )
                )

    kit = home()
    sofa = kit.items[0].model_copy(update={"depth_mm": 1000})
    problem = request_for(room_plan(), kit.replace_item(sofa, "kit-12"))
    answer = PlacementService(Alternatives(), PolygonValidator()).solve(problem, 1)
    assert answer.status == Status.MEASURE
    assert answer.clearance_mm is not None
    assert answer.clearance_mm.lower_bound == 849
    assert answer.positions[0].y == 51


def test_closet_prefers_a_blank_wall_over_a_window_without_moving_pins():
    case = request_for(room_plan(4800, 3600))
    window = case.plan.windows[0]
    opening = LineString([window.start, window.end])
    layout = recheck(case)
    closet = case.furniture.items[2]
    assert footprints(closet, layout.positions[2])[0].distance(opening) >= 150
    pin = Position(x=1900, y=3000, room_id="living")
    pinned = closet.model_copy(update={"fixed": pin})
    solo = case.furniture.model_copy(update={"items": (pinned,)})
    fixed_layout = recheck(request_for(case.plan, solo))
    assert fixed_layout.positions[0].model_dump(exclude={"item_id"}) == pin.model_dump()
