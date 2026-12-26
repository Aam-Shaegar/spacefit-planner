import argparse
import json
from hashlib import sha256
from math import dist
from pathlib import Path
from time import perf_counter

import cv2 as cv
import numpy as np

from recognition.input import decode
from recognition.network import Weights
from recognition.predict import predict
from recognition.trace import segmentation
from spacefit.domain.search import Extraction
from spacefit.domain.vision import Binding, Control, Crop, Measurements
from spacefit.service.scale import ScaleCalibrator
from training.corpus import Example, Gap, grouped
from training.documents import pdf_bytes
from training.train import samples


def match(expected: tuple[Gap, ...], result: Extraction) -> int:
    lines = {line.id: line for line in result.lines}
    edges: list[list[int]] = []
    for candidate in result.openings:
        wall = lines.get(candidate.wall_id or "")
        valid = []
        if wall:
            axis = int(wall.start[0] == wall.end[0])
            center = (
                (candidate.start[0] + candidate.end[0]) / 2,
                (candidate.start[1] + candidate.end[1]) / 2,
            )
            for i, gap in enumerate(expected):
                if gap.axis != axis or candidate.kind != ("door" if gap.kind == 1 else "window"):
                    continue
                if abs(wall.start[1 - axis] - gap.offset) > 5:
                    continue
                if 10 * dist(gap.middle, center) <= 50:
                    valid.append(i)
        edges.append(valid)
    paired: dict[int, int] = {}

    def claim(index: int, seen: set[int]) -> bool:
        for i in edges[index]:
            if i in seen:
                continue
            seen.add(i)
            if i not in paired or claim(paired[i], seen):
                paired[i] = index
                return True
        return False

    return sum(claim(index, set()) for index in range(len(edges)))


def hidden_error(example: Example, result: Extraction) -> float | None:
    lines = {line.id: line for line in result.lines}
    marks: list[Control] = []
    bindings = {}
    for label in result.labels:
        if len(label.line_ids) != 1 or not label.unit or label.confidence < 0.9 or len(marks) >= 12:
            return None
        line = lines[label.line_ids[0]]
        length = round(
            float(label.text.replace(",", ".")) * {"mm": 1, "cm": 10, "m": 1000}[label.unit]
        )
        if not 2 <= length <= 100000 or dist(line.start, line.end) < 3:
            return None
        marks.append(Control(start=line.start, end=line.end, length_mm=length))
        bindings[label.id] = Binding(line_id=line.id, unit=label.unit)
    scale = ScaleCalibrator().fit(Measurements(marks=tuple(marks), choices=bindings), result)
    if not scale.calibration:
        return None
    scales = scale.calibration.x_mm_px, scale.calibration.y_mm_px
    return max(
        abs((gap.end - gap.start) * scales[gap.axis] / (10 * (gap.end - gap.start)) - 1)
        for gap in example.truth
    )


def score(examples: list[Example], weights: Weights | None) -> dict:
    hits = truth = proposed = rooms = words = read = word_hits = 0
    union = intersection = 0
    errors, latencies = [], []
    digests = []
    for item in examples:
        start = perf_counter()
        if item.source == "pdf":
            result = decode(pdf_bytes(item), 0, Crop(), weights)
            mask = segmentation(item.image, weights)
        else:
            mask = segmentation(item.image, weights)
            result = predict(item.image, weights, mask=mask)
        latencies.append((perf_counter() - start) * 1000)
        digests.append(sha256(result.model_dump_json().encode()).hexdigest())
        rooms += int(len(result.rooms) == 1 + item.template.partition)
        truth += len(item.truth)
        proposed += len(result.openings)
        hits += match(item.truth, result)
        union += int(np.count_nonzero(mask | item.wall))
        intersection += int(np.count_nonzero(mask & item.wall))
        words += len(item.dimensions)
        read += len(result.labels)
        word_hits += len(set(item.dimensions) & {value.text for value in result.labels})
        error = hidden_error(item, result)
        if error is not None:
            errors.append(error)
    return {
        "drawings": len(examples),
        "openingTP": hits,
        "openingFP": proposed - hits,
        "openingFN": truth - hits,
        "openingF1": 2 * hits / max(1, truth + proposed),
        "wallsIoU": intersection / max(1, union),
        "roomCountMatches": rooms,
        "labelsF1": 2 * word_hits / max(1, read + words),
        "scaleAccepted": len(errors),
        "scalePass": sum(error <= 0.01 + 1e-10 for error in errors),
        "maxScaleError": max(errors) if errors else None,
        "p95Ms": float(np.percentile(latencies, 95)),
        "predictions": digests,
    }


def evaluate(path: Path, sealed: bool) -> dict:
    record = json.loads((path / "manifest.json").read_text())
    seed = record["seed"]
    weights = Weights.load(path / "weights.npz", record["sha256"])
    split = grouped(seed, sum(map(len, record["groups"].values())))
    if any(
        [t.group for t in items] != [r["group"] for r in record["groups"][key]]
        for key, items in split.items()
    ):
        raise ValueError("Разбиение изменилось")
    results = {}
    for part in ("test", "external") if sealed else ("validation",):
        for source in ("scan", "photo", "pdf"):
            batch = list(samples(split[part], seed, (source,)))
            for name, bundle in (("morphology", None), ("network", weights)):
                key = f"{part}/{source}/{name}"
                results[key] = score(batch, bundle)
                print(
                    key,
                    {
                        k: round(value, 4) if isinstance(value, float) else value
                        for k, value in results[key].items()
                        if k != "predictions"
                    },
                    flush=True,
                )
    artifact = {"sha256": record["sha256"], "synthetic": True, "sealed": sealed, "results": results}
    output = path / ("held-out.json" if sealed else "validation.json")
    with output.open("x") as handle:
        json.dump(artifact, handle, ensure_ascii=False, indent=2, allow_nan=False)
    return artifact


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("model", type=Path)
    cli.add_argument("--sealed", action="store_true")
    args = cli.parse_args()
    cv.setNumThreads(1)
    evaluate(args.model, args.sealed)
