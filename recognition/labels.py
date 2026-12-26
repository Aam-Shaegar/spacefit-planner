import re
from math import hypot
from typing import Literal

import cv2 as cv
import numpy as np
from shapely import LineString, Point

from recognition.features import glyph
from recognition.network import Weights
from spacefit.domain.search import Label, PixelLine

Reading = tuple[str, tuple[float, float], float]


def _read(crop: np.ndarray, weights: Weights) -> list[Reading]:
    binary = (crop < 149).astype(np.uint8) * 255
    _, _, stats, _ = cv.connectedComponentsWithStats(binary)
    boxes = [
        (x, y, w, h)
        for x, y, w, h, n in stats[1:].tolist()
        if 2 <= w <= 26 and 2 <= h <= 33 and n >= 4 and w <= 1.4 * h
    ]
    boxes.sort()
    clusters: list[list[tuple[int, int, int, int]]] = []
    for box in boxes[:60]:
        x, y, w, h = box
        if clusters:
            a, b, c, d = clusters[-1][-1]
            if 0 <= x - a - c <= max(6, d * 0.7) and abs(y + h - b - d) < max(6, h * 0.5):
                clusters[-1].append(box)
                continue
        clusters.append([box])
    result = []
    for group in clusters:
        if not 2 <= len(group) <= 7 or max(h for _, _, _, h in group) < 7:
            continue
        cap = max(h for _, _, _, h in group)
        features = np.stack([glyph(binary[y : y + h, x : x + w], cap) for x, y, w, h in group])
        predicted = weights.digit.predict(features)
        symbols = predicted.argmax(axis=1)
        text = "".join("0123456789,"[n] for n in symbols)
        score = float(predicted.max(axis=1).mean())
        if re.fullmatch(r"[1-9][0-9]{0,4}(?:,[0-9]{1,3})?", text) and score >= weights.digit_cut:
            left, top = group[0][:2]
            end = group[-1][0] + group[-1][2]
            result.append((text, ((left + end) / 2, top + group[0][3] / 2), score))
    return result


def scan(gray: np.ndarray, lines: tuple[PixelLine, ...], weights: Weights) -> list[Reading]:
    found: list[Reading] = []
    for line in [line for line in lines if line.kind == "dimension"][:48]:
        vertical = line.start[0] == line.end[0]
        if vertical:
            plane = np.rot90(gray, -1)
            offset = int(line.start[0])
            along = plane.shape[1] - int((line.start[1] + line.end[1]) / 2)
        else:
            plane = gray
            offset = int(line.start[1])
            along = int((line.start[0] + line.end[0]) / 2)
        left = max(0, along - 115)
        for start, end in ((max(0, offset - 46), offset - 2), (offset + 3, offset + 46)):
            if start >= plane.shape[0] or end - start < 7:
                continue
            crop = plane[start:end, left : along + 115]
            for flip in (False, True):
                records = _read(np.rot90(crop, 2) if flip else crop, weights)
                for text, (x, y), confidence in records:
                    if flip:
                        x, y = crop.shape[1] - x, crop.shape[0] - y
                    x += left
                    y += start
                    if vertical:
                        x, y = y, gray.shape[0] - x
                    current = (text, (x, y), confidence)
                    index = next(
                        (i for i, (_, p, _) in enumerate(found) if hypot(x - p[0], y - p[1]) < 12),
                        None,
                    )
                    if index is None:
                        found.append(current)
                    elif found[index][2] < confidence:
                        found[index] = current
    return found[:128]


def associate(readings: list[Reading], lines: tuple[PixelLine, ...]) -> tuple[Label, ...]:
    sizes = [line for line in lines if line.kind == "dimension"]
    if not sizes:
        sizes = list(lines)
    geometries = {line.id: LineString((line.start, line.end)) for line in sizes}
    result = []
    for i, (text, center, confidence) in enumerate(readings[:128]):
        point = Point(center)
        distances = sorted((line.distance(point), key) for key, line in geometries.items())
        limit = min(70, distances[0][0] + 22) if distances else 0
        near = tuple(key for distance, key in distances if distance <= limit)[:8]
        unit: Literal["mm", "cm", "m"] | None = None
        if re.fullmatch(r"\d+[.,]\d+", text):
            unit = "m"
        elif text.isdigit():
            unit = "mm" if len(text) >= 4 else "cm"
        result.append(
            Label(
                id=f"n{i}",
                text=text,
                center=center,
                line_ids=near,
                confidence=confidence,
                unit=unit,
            )
        )
    return tuple(result)
