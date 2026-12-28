import pytest
from pydantic import ValidationError

from spacefit.domain.search import Extraction, Label, PixelLine
from spacefit.domain.vision import Binding, Control, Crop, Measurements
from spacefit.service.scale import ScaleCalibrator, proposal


def controls(y=1020, **fields):
    return Measurements(
        marks=(
            Control(start=(0, 0), end=(100, 0), length_mm=1000),
            Control(start=(0, 0), end=(0, 100), length_mm=y),
        ),
        **fields,
    )


def response():
    return Extraction(
        width_px=500,
        height_px=400,
        method="scan",
        version="v1",
        lines=(
            PixelLine(id="A", start=(0, 0), end=(0, 340), confidence=0.94),
            PixelLine(id="B", start=(450, 0), end=(450, 320), confidence=0.98),
        ),
        openings=(
            PixelLine(id="west", start=(0, 250), end=(0, 130), confidence=0.98),
            PixelLine(id="east", start=(450, 250), end=(450, 130), confidence=0.92),
        ),
        labels=(
            Label(
                id="h", text="3,4", unit="m", line_ids=("A", "B"), center=(150, 100), confidence=0.5
            ),
        ),
        rooms=(((0, 0), (450, 0), (450, 340), (0, 340), (0, 0)),),
    )


def test_sf03_two_percent_and_threshold():
    wrong = ScaleCalibrator().fit(controls())
    assert wrong.divergence == pytest.approx(0.02)
    assert wrong.status == "needs_measurement" and wrong.calibration is None
    assert (wrong.x_mm_px, wrong.y_mm_px) == (10, 10.2)
    assert ScaleCalibrator().fit(controls(1010)).status == "ready"
    assert ScaleCalibrator().fit(controls(1011)).status == "needs_measurement"
    assert ScaleCalibrator().fit(controls(1000, perspective=True)).status == "needs_measurement"
    one = Measurements(marks=controls().marks[:1])
    assert ScaleCalibrator().fit(one).reasons[0].endswith("Y")
    assert ScaleCalibrator().fit(Measurements(marks=())).status == "needs_measurement"


def test_sf04_two_bindings_and_axis_conflict():
    result = response()
    assert result.model_dump(by_alias=True)["labels"][0]["lineIds"] == ("A", "B")
    for value in [
        Binding(),
        Binding(unit="m"),
        Binding(line_id="A"),
        Binding(line_id="B", unit="m"),
        Binding(line_id="A", unit="cm"),
    ]:
        estimate = ScaleCalibrator().fit(controls(1000, choices={"h": value}), result)
        assert estimate.status == "needs_measurement"
        assert estimate.calibration is None
    bindings = {"h": Binding(line_id="A", unit="m")}
    accepted = ScaleCalibrator().fit(controls(1000, choices=bindings), result)
    assert accepted.status == "ready"
    assert accepted.tolerance_mm is not None and accepted.tolerance_mm > 0
    plan = proposal(result, accepted, "v1", "image/png")
    assert plan.rooms[0].outline[0] == (0, 3400)
    assert plan.doors[0].start == (0, 900) and plan.doors[0].end == (0, 2100)
    assert not plan.checked
    wrong = ScaleCalibrator().fit(controls(1000, choices=bindings, area=100), result)
    assert wrong.status == "needs_measurement"


def test_uncertainty_and_empty_contour():
    calibrator = ScaleCalibrator()
    inputs = controls(1000)
    rough = Measurements(
        marks=tuple(m.model_copy(update={"endpoint_px": 1.5}) for m in inputs.marks)
    )
    rough_mm = calibrator.fit(rough).tolerance_mm
    baseline_mm = calibrator.fit(inputs).tolerance_mm
    assert rough_mm is not None and baseline_mm is not None and rough_mm > baseline_mm
    empty = response().model_copy(update={"rooms": (), "labels": ()})
    assert calibrator.fit(inputs, empty).status == "needs_measurement"
    with pytest.raises(ValidationError):
        Crop(left=0.95, right=0.02)
    with pytest.raises(ValidationError):
        Extraction.model_validate({**response().model_dump(), "width_px": 25})
    with pytest.raises(ValidationError):
        Control(start=(0, 0), end=(1, 0), length_mm=1)
    more = Control(start=(60, 0), end=(160, 0), length_mm=1100)
    assert calibrator.fit(Measurements(marks=inputs.marks + (more,))).status == "needs_measurement"
