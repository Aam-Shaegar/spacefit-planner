from dataclasses import replace
from itertools import combinations

import cv2 as cv
import numpy as np
import pytest

from recognition.input import decode
from recognition.labels import associate
from recognition.network import Weights
from recognition.predict import predict
from spacefit.domain.search import PixelLine
from spacefit.domain.vision import Crop
from training.corpus import Template, grouped, render
from training.documents import pdf_bytes
from training.evaluate import hidden_error, match
from training.fit import cross_entropy, fit
from training.train import train


@pytest.fixture(scope="session")
def vision_model(tmp_path_factory):
    directory = tmp_path_factory.mktemp("training") / "model"
    report = train(directory, groups=48, version="check-1")
    return directory, report, Weights.load(directory / "weights.npz", report["sha256"])


def test_grouping_and_batch_alignment():
    partition = grouped(1704, 48)
    grouped_ids = [{t.group for t in items} for items in partition.values()]
    assert len(set.union(*grouped_ids)) == 48
    assert all(not a & b for a, b in combinations(grouped_ids, 2))
    t = partition["validation"][0]
    assert replace(t, center=100 - t.center).group == t.group
    assert {t.builder for t in partition["external"]} == {4}
    assert all(t.builder != 4 for t in partition["train"])
    with pytest.raises(ValueError):
        fit(np.ones((4, 2)), np.zeros(4), 2, 3, 1, np.random.default_rng(42))
    assert cross_entropy(np.array([[0.2, 0.8]]), np.array([1])) == pytest.approx(-np.log(0.8))


def test_learning_and_weight_integrity(vision_model, tmp_path):
    path, report, weights = vision_model
    assert report["parity"] and all(series[-1] < series[0] for series in report["loss"].values())
    assert report["digitAccuracy"] > 0.9
    checksum = weights.save(tmp_path / "second.npz")
    assert checksum == report["sha256"]
    with pytest.raises(ValueError):
        Weights.load(path / "weights.npz", "0" * 64)


@pytest.mark.parametrize("partition", [False, True])
def test_comma_wall_and_openings(vision_model, partition):
    model = vision_model[2]
    example = render(Template(450, 340, 50, partition, 2), "scan", int(partition), 99)
    result = predict(example.image, model)
    assert {label.text for label in result.labels} == {"4500", "3,4"}
    assert len(result.rooms) == 1 + partition
    assert len(result.transitions) == int(partition)
    assert match(example.truth, result) == len(example.truth) == len(result.openings)
    assert hidden_error(example, result) <= 0.01
    duplicate = result.openings[0].model_copy(update={"id": "duplicate"})
    duplicated = result.model_copy(update={"openings": result.openings + (duplicate,)})
    assert match(example.truth, duplicated) == len(example.truth)
    assert predict(example.image, None).method == "baseline"


def test_vector_first_and_png_fallback(vision_model):
    model = vision_model[2]
    example = render(Template(450, 340, 50, False, 1), "pdf", 0, 91)
    data = pdf_bytes(example)
    output = decode(data, 0, Crop(), model)
    assert output.method == "vector" and len(output.rooms) == 1
    assert match(example.truth, output) == 3
    turned = decode(data, 0, Crop(rotation=90), model)
    assert turned.height_px == output.width_px and turned.width_px == output.height_px
    assert {n.text for n in turned.labels} == set(example.dimensions)
    encoded = cv.imencode(".png", example.image)[1].tobytes()
    raster = decode(encoded, 0, Crop(left=0.02, right=0.95), model)
    assert raster.method == "raster" and raster.width_px < output.width_px


def test_sf04_associates_both_lines_and_detects_perspective(vision_model):
    lines = tuple(
        PixelLine(id=f"d{i}", start=(50, y), end=(390, y), confidence=0.91, kind="dimension")
        for i, y in enumerate((50, 85, 200))
    )
    found = associate([("3,4", (155, 67), 0.9)], lines)[0]
    assert found.unit == "m" and set(found.line_ids) == {"d0", "d1"}
    blank = np.full((300, 400), 255, np.uint8)
    assert not predict(blank, vision_model[2]).rooms
    cv.line(blank, (20, 30), (331, 80), 0, 6)
    assert predict(blank, vision_model[2]).perspective
