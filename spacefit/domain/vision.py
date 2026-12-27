from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from spacefit.domain.model import (
    Angle,
    Calibration,
    Identifier,
    Length,
    Offset,
    PlanRevision,
    Value,
)
from spacefit.domain.quality import Source

Pixel = Annotated[float, Field(ge=0, le=4096)]
Ratio = Annotated[float, Field(ge=0, le=1)]
PixelPoint = tuple[Pixel, Pixel]


class Crop(Value):
    left: Ratio = 0
    top: Ratio = 0
    right: Ratio = 1
    bottom: Ratio = 1
    rotation: Angle = 0

    @model_validator(mode="after")
    def has_area(self) -> Self:
        if self.right - self.left < 0.02 or self.bottom - self.top < 0.02:
            raise ValueError("Выделите квартиру целиком")
        return self


class ExtractRequest(Value):
    asset_id: Identifier
    source: Source | None = None
    page: int = Field(ge=0, lt=80)
    crop: Crop = Crop()


class Control(Value):
    start: PixelPoint
    end: PixelPoint
    length_mm: Length
    accuracy_mm: Offset = 1
    endpoint_px: float = Field(default=0.5, ge=0.1, le=20)

    @property
    def axis(self) -> int:
        return int(abs(self.start[1] - self.end[1]) > abs(self.start[0] - self.end[0]))

    @property
    def pixels(self) -> float:
        return abs(self.end[self.axis] - self.start[self.axis])

    @model_validator(mode="after")
    def usable(self) -> Self:
        if self.pixels <= 2 * self.endpoint_px or self.accuracy_mm >= self.length_mm:
            raise ValueError("Погрешность не может превышать длину")
        return self


class Binding(Value):
    line_id: Identifier | None = None
    unit: Literal["m", "mm", "cm"] | None = None
    ignored: bool = False


class Measurements(Value):
    marks: tuple[Control, ...] = Field(max_length=12)
    choices: dict[Identifier, Binding] = Field(default_factory=dict, max_length=128)
    perspective: bool = False
    area: float | None = Field(default=None, gt=0, le=10000)


class ScaleEstimate(Value):
    status: Literal["ready", "needs_measurement"]
    x_mm_px: float | None = None
    y_mm_px: float | None = None
    divergence: float | None = None
    tolerance_mm: int | None = None
    reasons: tuple[str, ...] = ()
    calibration: Calibration | None = None
    proposed: PlanRevision | None = None


class Review(Value):
    prediction_id: Identifier
    measures: Measurements
    plan: PlanRevision
    expected: Identifier | None = None
    confirmed: bool
    allow_training: bool = False


class Assignment(Value):
    version: str
    lane: Literal["primary", "shadow", "canary", "recheck"]
    original_id: Identifier | None = None


class Recognition(Value):
    id: Identifier
    request: ExtractRequest
    assignment: Assignment
    layer_hash: str | None = None


class Evidence(Value):
    prediction_id: Identifier
    measures: Measurements
    allow_training: bool
    corrected: bool
    rule_version: str = "scale-1"


class Underlay(Value):
    withdrawn: bool = False
    recheck_id: Identifier | None = None
    recheck_state: str | None = None
    prediction_id: Identifier
    measures: Measurements
    training_allowed: bool
    request: ExtractRequest
    width_px: int
    height_px: int
