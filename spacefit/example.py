from spacefit.domain.model import (
    Door,
    FurnitureRevision,
    Item,
    PlanRevision,
    Position,
    Room,
    RouteRequirement,
    Segment,
)


def room_plan(
    width: int = 4500, height: int = 3400, revision: str = "p17-4", type_id: str = "p17"
) -> PlanRevision:
    outline = ((0, 0), (width, 0), (width, height), (0, height), (0, 0))
    return PlanRevision(
        id=revision,
        type_id=type_id,
        title="Студия у парка",
        rooms=(Room(id="living", name="Гостиная", outline=outline),),
        doors=(
            Door(id="entrance", start=(0, 900), end=(0, 2100), swing=0),
            Door(id="balcony", start=(width, 900), end=(width, 2100), swing=0),
        ),
        windows=(
            Segment(id="north", start=(width // 2 - 1350, height), end=(width // 2 + 1350, height)),
        ),
        source="synthetic",
        checked=True,
        reviewed_by="fixture",
    )


def home(pinned: bool = False) -> FurnitureRevision:
    def pin(x: int, y: int) -> Position | None:
        return Position(room_id="living", x=x, y=y) if pinned else None

    sofa = Item(
        id="sofa", name="Диван", kind="sofa", width_mm=2200, depth_mm=950, fixed=pin(1150, 50)
    )
    desks = tuple(
        Item(
            id=f"desk-{i}",
            name=f"Рабочий стол {i}",
            kind="desk",
            width_mm=1200,
            depth_mm=700,
            front_mm=700,
            fixed=pin(x, 2650),
        )
        for i, x in enumerate((975, 2325), start=1)
    )
    return FurnitureRevision(id="home-7", items=(sofa, *desks))


def passage() -> RouteRequirement:
    return RouteRequirement(origin="entrance", target="balcony", width_mm=800)
