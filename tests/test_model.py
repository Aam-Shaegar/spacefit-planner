import pytest
from pydantic import ValidationError

from spacefit.domain.model import (
    Clearance,
    FurnitureRevision,
    Item,
    PlanRevision,
    Room,
    RouteRequirement,
)
from spacefit.example import home, passage, room_plan


def test_sf01_and_sf02_section_is_not_the_entire_route():
    first = home(True)
    changed = Item.model_validate({**first.items[0].model_dump(), "depth_mm": 1100})
    second = first.replace_item(changed, "home-8")
    assert second.parent_id == first.id and first.items[0].depth_mm == 950
    for furniture, expected in ((first, (950, 900, False)), (second, (800, 750, True))):
        sofa, desk, _ = furniture.items
        gap = 3400 - sofa.margin_mm - sofa.depth_mm - desk.depth_mm - desk.front_mm - desk.margin_mm
        section = Clearance(nominal=gap, first_error_mm=25, second_error_mm=25)
        assert (
            gap,
            section.lower_bound(),
            section.needs_measurement(passage().width_mm),
        ) == expected
    with pytest.raises(ValidationError):
        first.items[0].__setattr__("depth_mm", 1100)
    with pytest.raises(ValidationError):
        first.replace_item(changed, first.id)


@pytest.mark.parametrize(("gap", "expected"), [(799, True), (800, False), (801, False)])
def test_limit(gap, expected):
    value = Clearance(nominal=gap + 50, first_error_mm=25, second_error_mm=25)
    assert value.needs_measurement(800) == expected
    assert Clearance(nominal=20, first_error_mm=25, second_error_mm=25).lower_bound() == 0


@pytest.mark.parametrize("size", [-1, 0, 1.25, "120", True, 100001])
def test_bad_sizes(size):
    with pytest.raises(ValidationError):
        RouteRequirement(origin="a", target="b", width_mm=size)
    with pytest.raises(ValidationError):
        Item.model_validate({**home().items[0].model_dump(), "depth_mm": size})


@pytest.mark.parametrize(
    "outline",
    [
        [(0, 0), (0, 2), (2, 0), (2, 2)],
        [(0, 0), (2, 2), (0, 2), (2, 0), (0, 0)],
        [(0, 0), (1, 0), (2, 0), (0, 0)],
    ],
)
def test_invalid_boundary(outline):
    with pytest.raises(ValidationError):
        Room(id="room", name="Кухня", outline=outline)


def test_published_plan_requires_data_and_distinct_objects():
    plan = room_plan()
    for update in (
        {"rooms": ()},
        {"reviewed_by": None},
        {"doors": plan.doors * 2},
        {"source": "scan"},
    ):
        with pytest.raises(ValidationError):
            PlanRevision.model_validate({**plan.model_dump(), **update})
    with pytest.raises(ValidationError):
        FurnitureRevision(id="bad", items=home().items * 2)
    assert PlanRevision.model_validate_json(plan.model_dump_json(by_alias=True)) == plan
    assert passage().model_dump(by_alias=True) == {
        "from": "entrance",
        "to": "balcony",
        "widthMm": 800,
    }
