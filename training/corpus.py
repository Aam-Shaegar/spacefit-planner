from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import product

import cv2 as cv
import numpy as np

from recognition.features import glyph, opening_features, wall_features


@dataclass(frozen=True)
class Template:
    width: int
    height: int
    center: int
    partition: bool
    builder: int

    @property
    def group(self) -> str:
        signature = (self.width, self.height, self.partition)
        return sha256(str(signature).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Gap:
    wall: str
    axis: int
    offset: int
    start: int
    end: int
    kind: int
    thickness: int

    def feature(self, image: np.ndarray) -> np.ndarray:
        return opening_features(image, self.axis, self.offset, self.start, self.end, self.thickness)

    @property
    def middle(self) -> tuple[float, float]:
        center = (self.start + self.end) / 2
        return (center, self.offset) if self.axis == 0 else (self.offset, center)


@dataclass(frozen=True)
class Example:
    template: Template
    image: np.ndarray
    wall: np.ndarray
    gaps: tuple[Gap, ...]
    truth: tuple[Gap, ...]
    bars: tuple[tuple[int, int, int, int], ...]
    dimensions: tuple[str, str]
    source: str
    rotation: int


def grouped(seed: int, count: int) -> dict[str, list[Template]]:
    if not 16 <= count <= 60:
        raise ValueError("Разрешено 16–60 исходных групп")
    rng = np.random.default_rng(seed)
    sizes = {
        "validation": round(count * 0.15),
        "test": round(count * 0.125),
        "external": round(count * 0.125),
    }
    sizes["train"] = count - sum(sizes.values())
    base = list(product(range(340, 541, 40), range(240, 401, 40), (False, True)))
    holdout = list(product(range(320, 521, 40), range(260, 381, 40), (False, True)))
    fixed = np.random.default_rng(42)
    fixed.shuffle(base)
    fixed.shuffle(holdout)
    candidates = {
        "train": base[:36],
        "validation": base[36:],
        "test": holdout[:24],
        "external": holdout[24:],
    }
    split: dict[str, list[Template]] = {}
    for part, available in candidates.items():
        split[part] = []
        for width, height, partition in available[: sizes[part]]:
            builder = 4 if part == "external" else int(rng.integers(1, 4))
            center = int(rng.choice((38, 48, 60)))
            split[part].append(Template(width, height, center, partition, builder))
    return split


def rotate_gap(gap: Gap, width: int, height: int, turns: int) -> Gap:
    for _ in range(turns):
        if gap.axis == 0:
            gap = Gap(
                gap.wall, 1, height - 1 - gap.offset, gap.start, gap.end, gap.kind, gap.thickness
            )
        else:
            gap = Gap(
                gap.wall,
                0,
                gap.offset,
                height - 1 - gap.end,
                height - 1 - gap.start,
                gap.kind,
                gap.thickness,
            )
        width, height = height, width
    return gap


def render(template: Template, source: str, variant: int, seed: int) -> Example:
    if source not in {"pdf", "scan", "photo"}:
        raise ValueError("Недопустимый источник")
    rng = np.random.default_rng(seed)
    w, h = template.width, template.height
    t = int(rng.integers(6, 14)) if template.builder != 4 else 15
    a, b = 68, 55
    r, d = a + w, b + h
    canvas: np.ndarray = np.full((d + 87, r + a + 1), 255, np.uint8)
    mask = np.zeros_like(canvas)
    bars = []
    gaps = []

    def bar(left: int, top: int, right: int, bottom: int, wall: bool = True) -> None:
        cv.rectangle(canvas, (left, top), (right, bottom), 0, -1)
        if wall:
            cv.rectangle(mask, (left, top), (right, bottom), 1, -1)
        bars.append((left, top, right, bottom))

    center = b + round(h * template.center / 100)
    door = int(rng.integers(72, min(118, h // 2)))
    window = int(rng.integers(92, min(w // 2, 205)))
    mid = a + w // 2
    west, east = center, center + 6
    frame = a + w // 4 if template.partition else mid
    half = min(window // 2, w // 6 if template.partition else window // 2)
    bar(a - t, b - t, frame - half, b - 1)
    bar(frame + half, b - t, r + t - 1, b - 1)
    for shift in (-t + 1, -2):
        bar(frame - half, b + shift, frame + half, b + shift, False)
    gaps.append(Gap("north", 0, b - t // 2, frame - half, frame + half, 2, t))
    bar(a - t, d, r + t - 1, d + t - 1)
    columns = [("west", a - t, west), ("east", r, east)]
    if template.partition:
        columns.append(("middle", mid - t // 2, center))
    for wall, x, y in columns:
        lo, hi = y - door // 2, y + door // 2
        bar(x, b, x + t - 1, lo)
        bar(x, hi, x + t - 1, d)
        gaps.append(Gap(wall, 1, x + t // 2, lo, hi, 1, t))
        if variant == 1 and source != "pdf":
            hinge = (x + t // 2, lo)
            direction = -1 if wall == "east" else 1
            cv.line(canvas, hinge, (hinge[0] + direction * door, lo), 60, 1)
            cv.ellipse(
                canvas,
                hinge,
                (door, door),
                0,
                0 if direction > 0 else 90,
                90 if direction > 0 else 180,
                75,
                1,
            )
    if variant % 2:
        canvas = cv.flip(canvas, 1)
        mask = cv.flip(mask, 1)
        edge = canvas.shape[1] - 1
        gaps = [
            Gap(
                g.wall,
                g.axis,
                edge - g.offset if g.axis else g.offset,
                g.start if g.axis else edge - g.end,
                g.end if g.axis else edge - g.start,
                g.kind,
                g.thickness,
            )
            for g in gaps
        ]
        bars = [(edge - x2, y1, edge - x1, y2) for x1, y1, x2, y2 in bars]
    gaps.extend(
        (
            Gap("solid", 0, d + t // 2, mid - 50, mid + 50, 0, t),
            Gap("noise", 0, d + 40, a + 10, a + 100, 0, t),
            Gap("solid", 1, a - t // 2, b + 2, b + 26, 0, t),
        )
    )
    bar(a, d + 33, r, d + 33, False)
    bar(29, b, 29, d, False)
    for x in (a, r):
        bar(x, d + 28, x, d + 38, False)
    for y in (b, d):
        bar(24, y, 34, y, False)
    dimensions = (str(w * 10), str(h / 100).replace(".", ","))
    cv.putText(
        canvas, dimensions[0], (mid - 32, d + 62), cv.FONT_HERSHEY_SIMPLEX, 0.65, 0, 1, cv.LINE_AA
    )
    vertical = np.full((22, 70), 255, np.uint8)
    cv.putText(vertical, dimensions[1], (2, 17), cv.FONT_HERSHEY_SIMPLEX, 0.58, 0, 1, cv.LINE_AA)
    canvas[(b + d) // 2 - 35 : (b + d) // 2 + 35, :22] = np.rot90(vertical)
    if source != "pdf":
        if variant:
            cv.putText(canvas, "SF", (r - 55, 35), cv.FONT_HERSHEY_DUPLEX, 0.72, 90, 1)
            cv.rectangle(canvas, (r - 66, 10), (r, 43), 110, 2)
        if source == "photo":
            shade = np.linspace(0.78, 1, canvas.shape[1])
            canvas = cv.GaussianBlur((canvas * shade).astype(np.uint8), (3, 3), 0.9)
            noise = rng.normal(0, 4, canvas.shape)
            canvas = np.clip(canvas + noise, 0, 255).astype(np.uint8)
        encoded = cv.imencode(".jpg", canvas, [cv.IMWRITE_JPEG_QUALITY, int(rng.integers(44, 91))])[
            1
        ]
        decoded = cv.imdecode(encoded, cv.IMREAD_GRAYSCALE)
        if decoded is None:
            raise ValueError("Не удалось воспроизвести JPEG")
        canvas = decoded
    rotation = 0 if source == "pdf" else int(rng.integers(0, 4))
    truth = []
    for gap in gaps:
        if not gap.kind:
            continue
        face = b if gap.axis == 0 else mid if gap.wall == "middle" else a if gap.offset < mid else r
        truth.append(
            rotate_gap(
                Gap(gap.wall, gap.axis, face, gap.start, gap.end, gap.kind, gap.thickness),
                canvas.shape[1],
                canvas.shape[0],
                rotation,
            )
        )
    adjusted = tuple(rotate_gap(gap, canvas.shape[1], canvas.shape[0], rotation) for gap in gaps)
    return Example(
        template,
        np.rot90(canvas, -rotation).copy(),
        np.rot90(mask, -rotation).copy(),
        adjusted,
        tuple(truth),
        tuple(bars),
        dimensions,
        source,
        rotation,
    )


def training_rows(examples: list[Example], rng: np.random.Generator) -> tuple[np.ndarray, ...]:
    pixels, targets, openings, classes = [], [], [], []
    for example in examples:
        mask = example.wall
        features = wall_features(example.image)
        regions = (mask == 1, (mask == 0) & (example.image < 185), mask == 0)
        for group, count in zip(regions, (430, 220, 210), strict=True):
            y, x = np.nonzero(group)
            if not len(y):
                continue
            indices = rng.integers(len(y), size=count)
            key = y[indices], x[indices]
            pixels.append(features[key])
            targets.append(mask[key])
        for gap in example.gaps:
            for shift in (-1, 0, 1):
                observed = replace(
                    gap, start=gap.start + shift, end=gap.end - shift, offset=gap.offset + shift
                )
                openings.append(observed.feature(example.image))
                classes.append(gap.kind)
    return np.vstack(pixels), np.concatenate(targets), np.stack(openings), np.asarray(classes)


def digits(amount: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    sample = []
    targets = []
    for number, symbol in enumerate("0123456789,"):
        for i in range(amount):
            canvas: np.ndarray = np.zeros((48, 48), np.uint8)
            font = int(
                rng.choice(
                    [
                        cv.FONT_HERSHEY_SIMPLEX,
                        cv.FONT_HERSHEY_DUPLEX,
                        cv.FONT_HERSHEY_COMPLEX,
                        cv.FONT_HERSHEY_PLAIN,
                    ]
                )
            )
            text = "." if number == 10 and i % 3 == 0 else symbol
            scale = float(rng.uniform(0.49, 1.14))
            stroke = int(rng.integers(1, 3))
            cap = cv.getTextSize("8", font, scale, stroke)[0][1]
            cv.putText(
                canvas,
                text,
                (6, 31),
                font,
                scale,
                255,
                stroke,
                cv.LINE_AA,
            )
            matrix = cv.getRotationMatrix2D((21, 21), float(rng.uniform(-6, 6)), 1)
            canvas = cv.warpAffine(canvas, matrix, (48, 48))
            _, binary = cv.threshold(canvas, int(rng.integers(75, 151)), 255, cv.THRESH_BINARY)
            if np.count_nonzero(binary):
                sample.append(glyph(binary, cap))
                targets.append(number)
    return np.stack(sample), np.asarray(targets)
