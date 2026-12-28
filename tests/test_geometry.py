from time import monotonic

import pytest
from shapely import LineString, Polygon

from spacefit.domain.model import (
    Door,
    FurnitureRevision,
    Item,
    Obstacle,
    Placement,
    PlanRevision,
    Position,
    Preference,
    Room,
    Status,
)
from spacefit.domain.search import Candidate, Problem
from spacefit.example import home, passage, room_plan
from spacefit.geometry.route import Corridor
from spacefit.geometry.solver import CpSatSolver
from spacefit.geometry.validator import PolygonValidator, footprints
from spacefit.service.placement import PlacementService


def problem(plan=None, furniture=None):
    return Problem(
        plan=plan or room_plan(),
        furniture=furniture or home(),
        route=passage(),
        preferences=(Preference(goal="desks_near_window", weight=3),),
    )


def change(plan, **values):
    return PlanRevision.model_validate({**plan.model_dump(), **values})


def solve(case, seconds=1.5):
    return PlacementService(CpSatSolver(), PolygonValidator()).solve(case, seconds)


def test_sf01_solver_and_validator_check_entire_route():
    result = solve(problem())
    assert result.status == Status.VERIFIED
    assert (result.clearance_mm.nominal, result.clearance_mm.lower_bound) == (950, 900)
    assert result.trajectory[0][0] < 0 and result.trajectory[-1][0] > 4500
    assert len(result.positions) == 3
    assert sorted(p.y for p in result.positions) == [50, 2650, 2650]
    for pos in result.positions:
        item = next(i for i in home().items if i.id == pos.item_id)
        assert footprints(item, pos)[1].distance(LineString(result.trajectory)) >= 425


@pytest.mark.parametrize(
    ("depth", "status", "low"),
    [
        (1100, Status.MEASURE, 750),
        (1050, Status.VERIFIED, 800),
        (1051, Status.MEASURE, 799),
        (1101, Status.CONFLICT, 749),
    ],
)
def test_sf02_pin_depth_and_threshold(depth, status, low):
    first = home(True)
    sofa = first.items[0].model_copy(update={"depth_mm": depth})
    second = first.replace_item(sofa, "home-8")
    layout = solve(problem(furniture=second))
    assert layout.status == status
    assert layout.clearance_mm.nominal == low + 50 and layout.clearance_mm.lower_bound == low
    assert first.items[0].depth_mm == 950


def test_sf05_in_swing_not_wall():
    plan = room_plan()
    door = Door(id="entrance", start=(0, 900), end=(0, 2100), swing=-1)
    plan = change(plan, doors=(door, plan.doors[1]))
    desk = Item(id="desk", kind="desk", name="Стол", width_mm=600, depth_mm=400)
    case = problem(plan, FurnitureRevision(id="one", items=(desk,)))
    invalid = Candidate(
        positions=(Placement(item_id="desk", room_id="living", x=150, y=1100),), score=10**12
    )
    result = PolygonValidator().check(case, invalid)
    assert result.status == Status.CONFLICT
    assert [(i.code, i.objects) for i in result.violations] == [("door", ("desk", "entrance"))]


def test_sf06_deadline_and_deeper_search():
    case = problem()
    assert list(CpSatSolver().propose(case, monotonic() - 1)) == []
    out = solve(case, 0)
    assert out.status == Status.UNRESOLVED and out.violations[0].code == "limit"
    assert solve(case, 6).status == Status.VERIFIED


def test_proof_does_not_depend_on_search_budget():
    desk = Item(id="long", kind="desk", name="Стол", width_mm=4550, depth_mm=400, rotations=(0, 90))
    result = solve(problem(furniture=FurnitureRevision(id="one", items=(desk,))), 0)
    assert result.status == Status.CONFLICT and result.violations[0].code == "bounds"


def test_rejects_duplicate_wrong_and_missing_items():
    case = problem()
    position = Placement(item_id="sofa", x=100, y=100, room_id="living")
    for copies in (0, 1, 3):
        layout = PolygonValidator().check(case, Candidate(positions=(position,) * copies))
        assert layout.status == Status.UNRESOLVED


def test_door_sector_and_chair_zone_are_independent():
    plan = room_plan()
    cabinet = Obstacle(
        id="cab",
        kind="cabinet",
        outline=((1200, 2010), (1300, 2010), (1300, 2140), (1200, 2140), (1200, 2010)),
    )
    result = solve(problem(change(plan, obstacles=(cabinet,)), home(True)))
    assert result.violations[0].objects == ("desk-1", "cab")
    assert result.status == Status.CONFLICT


@pytest.mark.parametrize(
    ("angle", "zone"),
    [
        (0, (1000, 300, 2200, 1700)),
        (90, (1000, 1000, 2400, 2200)),
        (180, (1000, 1000, 2200, 2400)),
        (270, (300, 1000, 1700, 2200)),
    ],
)
def test_rotate_use_area(angle, zone):
    pos = Placement(item_id="desk-1", room_id="living", x=1000, y=1000, angle=angle)
    body, occupied = footprints(home().items[1], pos)
    assert occupied.bounds == zone and body.area == 1200 * 700


def test_bent_path_is_continuous_and_not_a_chord():
    plan = room_plan()
    obstacle = Polygon([(1800, 0), (2700, 0), (2700, 1950), (1800, 1950)])
    entrance, balcony = plan.doors
    corridor = Corridor.build(plan, entrance, balcony, [obstacle], [])
    path = corridor.path(800, 25)
    assert len(path) > 2
    assert LineString(path).distance(obstacle) >= 425
    assert corridor.maximum(25) >= 800
    barrier = Polygon([(1850, 0), (2600, 0), (2600, 3400), (1850, 3400)])
    closed = Corridor.build(plan, entrance, balcony, [barrier], [])
    assert closed.maximum(0) == 0 and not closed.path(100, 0)


def test_rooms_need_a_connecting_door():
    base = room_plan()
    left = Room(id="a", name="Холл", outline=((0, 0), (2100, 0), (2100, 3400), (0, 3400), (0, 0)))
    right = Room(
        id="b", name="Зал", outline=((2100, 0), (4500, 0), (4500, 3400), (2100, 3400), (2100, 0))
    )
    split = change(base, rooms=(left, right), windows=())
    entrance, balcony = base.doors
    closed = Corridor.build(split, entrance, balcony, [], [])
    assert closed.maximum(0) == 0
    short = Door(id="middle", start=(2100, 1000), end=(2100, 1825), swing=0)
    connected = change(split, doors=(*base.doors, short))
    passage_area = Corridor.build(connected, entrance, balcony, [], [])
    assert (passage_area.maximum(0), passage_area.maximum(25)) == (825, 775)


def test_second_solution_excludes_failed_combination():
    options = CpSatSolver().propose(problem(), monotonic() + 2)
    assert next(options).positions != next(options).positions


def test_single_pin_survives_solver_choices():
    original = home()
    item = original.items[0].model_copy(update={"fixed": Position(room_id="living", x=850, y=50)})
    result = solve(problem(furniture=original.replace_item(item, "pin")))
    assert result.status == Status.VERIFIED and result.positions[0].x == 850


def test_square_corner_is_not_a_proof_for_a_round_turn():
    base = room_plan(5000, 4500)
    one = Polygon([(1000, 0), (2100, 0), (2100, 1500), (1000, 1500)])
    two = Polygon([(2750, 2150), (5000, 2150), (5000, 4500), (2750, 4500)])
    entrance, balcony = base.doors
    corridor = Corridor.build(base, entrance, balcony, [one, two], [])
    assert corridor.connected(400) is None
    assert corridor.connected(400, optimistic=True) is not None
