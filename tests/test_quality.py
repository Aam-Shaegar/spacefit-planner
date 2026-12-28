from hashlib import sha256

import pytest
from pydantic import ValidationError

from spacefit.domain.quality import (
    Finding,
    Opening,
    QualityBatch,
    evaluate,
    match,
    upper_limit,
)


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def case(index: int, source="scan", valid=True, **changes) -> dict:
    item = {
        "group": digest(f"group-{index}"),
        "reference": digest(f"measurement-{index}"),
        "input": digest(f"file-{index}"),
        "prediction": digest(f"layer-{index}"),
        "source": source,
        "truth": [{"wall": "entrance", "centerMm": [1310, 0], "kind": "door"}],
        "proposed": [{"wall": "entrance", "centerMm": [1360, 0], "kind": "door"}],
        "hidden": [
            {"axis": "x", "actualMm": 1000, "estimatedMm": 1010},
            {"axis": "y", "actualMm": 1200, "estimatedMm": 1190},
        ],
        "suitable": True,
        "status": "verified",
        "confirmed": valid,
    }
    return {**item, **changes}


def batch(items, version="sf-vision-1.1", synthetic=True):
    return QualityBatch(
        version=version,
        artifact=digest("artifact"),
        protocol=digest("paired offline validation, failures and comparison"),
        synthetic=synthetic,
        findings=tuple(Finding.model_validate(item) for item in items),
    )


def test_one_sided_exact_binomial_count_and_empty_limit():
    assert upper_limit(0, 0) is None
    assert upper_limit(3, 3) == 1
    assert upper_limit(0, 300) == pytest.approx(1 - 0.05 ** (1 / 300))
    for sample_size in (300, 472):
        above = upper_limit(1, sample_size)
        assert above is not None and above > 0.01
    at_target = upper_limit(1, 473)
    assert at_target is not None and at_target <= 0.01
    assert upper_limit(20, 600) == pytest.approx(0.04806990980646)
    large_sample = upper_limit(2500, 5000)
    assert large_sample is not None and 0.5 < large_sample < 0.52
    with pytest.raises(ValueError):
        upper_limit(11, 10)


def test_matching_uses_each_opening_once_and_checks_wall_type_and_metric_distance():
    def door(center, wall="w", kind="door"):
        return Opening(wall=wall, center_mm=(center, 0), kind=kind)

    actual = (door(0), door(75))
    assert match(actual, (door(33), door(0))) == 2
    assert match(actual, (door(0), door(0))) == 1
    assert match(actual, (door(0, "b"), door(75, kind="window"), door(126))) == 0
    assert match((door(0),), (door(50),)) == 1
    assert match((door(0),), (door(51),)) == 0


def test_three_separate_gates_including_refusal_and_hidden_scale():
    samples = [case(i) for i in range(300)]
    samples += [case(i + 300, "photo", i != 0) for i in range(300)]
    samples += [
        case(i + 600, "pdf", status="unresolved", confirmed=None, hidden=None) for i in range(3)
    ]
    result = {score.source: score for score in evaluate(batch(samples))}
    assert result["scan"].passed and result["scan"].opening_f1 == 1
    assert result["scan"].scale_accuracy == 1
    assert result["photo"].false_confirmations == 1 and not result["photo"].passed
    assert result["photo"].recall == pytest.approx(299 / 300)
    assert result["pdf"].recall == 0 and result["pdf"].scale_accuracy is None
    assert not result["pdf"].passed and result["pdf"].upper95 is None
    assert not evaluate(batch(samples[:299]))[0].passed


def test_only_independent_measurements_and_no_unchecked_confirmations():
    for key in ("group", "input", "reference"):
        with pytest.raises(ValidationError):
            batch([case(0), case(1, **{key: case(0)[key]})])
    invalid_cases: tuple[dict[str, object], ...] = (
        {"confirmed": None},
        {"confirmed": True, "status": "unresolved"},
        {"confirmed": True, "suitable": False},
        {"hidden": [case(1)["hidden"][0]] * 2},
        {"hidden": []},
        {"reference": "a-file-without-digest"},
    )
    for changed in invalid_cases:
        with pytest.raises(ValidationError):
            batch([case(42, **changed)])


def test_exact_boundaries_require_all_metrics_on_same_source():
    controls = case(0)["hidden"]
    controls[0]["estimatedMm"] = 1011
    samples = [case(i, hidden=controls) if i < 15 else case(i) for i in range(300)]
    score = evaluate(batch(samples))[0]
    assert score.passed and score.scale_accuracy == 0.95
    samples[15]["hidden"] = controls
    assert not evaluate(batch(samples))[0].passed
    for i in range(40):
        samples[i]["proposed"] = []
    opening_f1 = evaluate(batch(samples))[0].opening_f1
    assert opening_f1 is not None and opening_f1 < 0.95
    assert not evaluate(batch([case(i, suitable=False, valid=False) for i in range(300)]))[0].passed


def test_file_assessment_excludes_even_successful_synthetic_result(tmp_path):
    from scripts.quality import assess

    report = tmp_path / "independent.json"
    data = batch([case(i) for i in range(300)])
    report.write_text(data.model_dump_json(by_alias=True))
    response = assess(report)
    assert response["results"][0]["passed"] and not response["qualified"]
    report.write_text(data.model_copy(update={"synthetic": False}).model_dump_json(by_alias=True))
    assert assess(report)["qualified"] == ["scan"]
