import argparse
import json
import platform
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import perf_counter, process_time

import cv2 as cv
import numpy as np

from recognition.network import Weights
from recognition.predict import predict
from training.corpus import Template, digits, grouped, render, training_rows
from training.fit import calibrate, fit


def samples(templates: list[Template], seed: int, sources: tuple[str, ...] = ("scan", "photo")):
    for template in templates:
        for variant in (0, 1):
            for source in sources:
                identity = f"{seed}:{template.group}:{source}:{variant}"
                number = int(sha256(identity.encode()).hexdigest()[:8], 16)
                yield render(template, source, variant, number)


def train(
    directory: Path,
    groups: int = 32,
    seed: int = 1704,
    version: str = "lab-1",
    hourly: float | None = None,
    initial: int | None = None,
) -> dict:
    if hourly is not None and not 0 <= hourly < 1e6:
        raise ValueError("Недопустимая ставка")
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    start, work = perf_counter(), process_time()
    split = grouped(seed, groups)
    rng = np.random.default_rng(seed)
    state = rng.bit_generator.state
    pixels, target, gaps, kinds = training_rows(list(samples(split["train"], seed)), rng)
    valid, truth, segments, labels = training_rows(list(samples(split["validation"], seed)), rng)
    symbols, codes = digits(235, rng)
    checks, answers = digits(55, rng)
    if initial is not None:
        rng = np.random.default_rng(initial)
    network_state = rng.bit_generator.state
    wall, loss_wall = fit(pixels, target, 2, 12, 6, rng)
    detector, loss_opening = fit(gaps, kinds, 3, 18, 85, rng)
    reader, loss_ocr = fit(symbols, codes, 11, 48, 20, rng)
    wall_cut = calibrate(wall.predict(valid)[:, 1], truth == 1, (0.35, 0.45, 0.5, 0.6, 0.7, 0.8))
    opening_cut = calibrate(
        detector.predict(segments)[:, 1:].max(axis=1),
        labels > 0,
        (0.4, 0.48, 0.55, 0.63, 0.74, 0.85),
    )
    read = reader.predict(checks)
    candidate = Weights(wall, detector, reader, wall_cut, opening_cut, 0.35, version)
    scores, correct = [], []
    for example in samples(split["validation"], seed):
        for label in predict(example.image, candidate).labels:
            scores.append(label.confidence)
            correct.append(label.text in example.dimensions)
    if not any(correct):
        raise ValueError("Нет читаемых контрольных подписей")
    digit_cut = calibrate(
        np.asarray(scores), np.asarray(correct), (0.45, 0.55, 0.65, 0.75, 0.8, 0.85, 0.9, 0.95)
    )
    weights = Weights(wall, detector, reader, wall_cut, opening_cut, digit_cut, version)
    model_hash = weights.save(directory / "weights.npz")
    loaded = Weights.load(directory / "weights.npz", model_hash)
    for name, row in (("wall", valid[:128]), ("opening", segments), ("digit", checks)):
        if not np.array_equal(
            getattr(weights, name).predict(row), getattr(loaded, name).predict(row)
        ):
            raise ValueError("Расхождение при загрузке артефакта")
    seconds = process_time() - work
    record = {
        "schema": 1,
        "version": version,
        "sha256": model_hash,
        "dataset": "SpaceFit synthetic drawings v1",
        "purpose": "laboratory",
        "customerFiles": 0,
        "provenance": "training/corpus.py",
        "rights": "Сгенерированные геометрические примитивы. Отдельная лицензия проекта не предоставлена.",
        "seed": seed,
        "rngInitial": state,
        "modelSeed": initial,
        "rngBeforeFit": network_state,
        "rngFinal": rng.bit_generator.state,
        "groups": {
            part: [dict(asdict(t), group=t.group) for t in templates]
            for part, templates in split.items()
        },
        "inputHash": sha256(
            b"".join(arr.tobytes() for arr in (pixels, target, gaps, kinds, symbols, codes))
        ).hexdigest(),
        "features": 2,
        "architecture": {"wall": [12, 12, 2], "opening": [10, 18, 3], "digit": [192, 48, 11]},
        "thresholds": [wall_cut, opening_cut, digit_cut],
        "loss": {"wall": loss_wall, "opening": loss_opening, "digit": loss_ocr},
        "digitAccuracy": float((read.argmax(axis=1) == answers).mean()),
        "optimizer": {"type": "Adam", "rate": 0.004, "batch": 256, "beta": [0.9, 0.999]},
        "seconds": perf_counter() - start,
        "cpuSeconds": seconds,
        "hourlyRub": hourly,
        "costRub": None if hourly is None else seconds * hourly / 3600,
        "runtime": {
            "os": platform.system(),
            "release": platform.release(),
            "processor": platform.machine(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "opencv": cv.__version__,
            "lock": sha256(Path("uv.lock").read_bytes()).hexdigest(),
        },
        "parity": True,
    }
    (directory / "manifest.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )
    return record


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("out", type=Path)
    cli.add_argument("--groups", type=int, default=32)
    cli.add_argument("--seed", type=int, default=1704)
    cli.add_argument("--initial", type=int)
    cli.add_argument("--version", default="lab-1")
    cli.add_argument("--hourly", type=float)
    args = cli.parse_args()
    cv.setNumThreads(1)
    summary = train(args.out, args.groups, args.seed, args.version, args.hourly, args.initial)
    print(
        json.dumps(
            {
                key: summary[key]
                for key in (
                    "version",
                    "sha256",
                    "thresholds",
                    "digitAccuracy",
                    "seconds",
                    "cpuSeconds",
                    "costRub",
                    "parity",
                )
            }
        )
    )
