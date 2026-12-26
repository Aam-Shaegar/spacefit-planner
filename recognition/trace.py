from dataclasses import dataclass
from itertools import combinations

import cv2 as cv
import numpy as np
from shapely import LineString, Polygon
from shapely.ops import polygonize, unary_union

from recognition.features import opening_features, wall_features
from recognition.network import Weights
from spacefit.domain.search import PixelLine


@dataclass(frozen=True)
class Stroke:
    axis: int
    offset: int
    start: int
    end: int
    depth: int

    def segment(self, pad: float = 0) -> LineString:
        if self.axis:
            return LineString([(self.offset, self.start - pad), (self.offset, self.end + pad)])
        return LineString([(self.start - pad, self.offset), (self.end + pad, self.offset)])

    def line(
        self,
        key: str,
        confidence: float,
        kind: str,
        wall: str | None = None,
        offset: float | None = None,
    ) -> PixelLine:
        normal = self.offset if offset is None else offset
        return PixelLine.model_validate(
            dict(
                id=key,
                kind=kind,
                confidence=confidence,
                wall_id=wall,
                start=(normal, self.start) if self.axis else (self.start, normal),
                end=(normal, self.end) if self.axis else (self.end, normal),
            )
        )


@dataclass(frozen=True)
class Wall:
    stroke: Stroke
    gaps: tuple[tuple[Stroke, str, float], ...]


@dataclass(frozen=True)
class Structure:
    lines: tuple[PixelLine, ...]
    openings: tuple[PixelLine, ...]
    rooms: tuple[tuple[tuple[float, float], ...], ...]
    transitions: tuple[tuple[int, int, str], ...]
    warnings: tuple[str, ...]


def segmentation(gray: np.ndarray, weights: Weights | None) -> np.ndarray:
    if weights:
        features = wall_features(gray)
        prediction = weights.wall.predict(features.reshape(-1, features.shape[2]))[:, 1]
        mask = (prediction.reshape(gray.shape) >= weights.wall_cut).astype(np.uint8)
    else:
        mask = (gray < 138).astype(np.uint8)
    return cv.morphologyEx(mask, cv.MORPH_OPEN, np.ones((3, 3), np.uint8))


def strokes(mask: np.ndarray, axis: int, thin: bool) -> list[Stroke]:
    data = mask.T if axis else mask
    distance = max(19, round(max(data.shape) * (0.075 if thin else 0.038)))
    kernel = np.ones((1, distance | 1), np.uint8)
    aligned = cv.morphologyEx(data, cv.MORPH_OPEN, kernel)
    _, _, stats, _ = cv.connectedComponentsWithStats(aligned, connectivity=8)
    result = []
    for x, y, w, h, area in stats[1:].tolist():
        if w < 2 * h or (thin and h > 3) or (not thin and h < 3) or area < w * h * 0.5:
            continue
        result.append(Stroke(axis, y + h // 2, x, x + w - 1, h))
    return sorted(result, key=lambda s: (s.offset, s.start))[:450]


def classify_gap(gray: np.ndarray, gap: Stroke, weights: Weights | None) -> tuple[str, float]:
    features = opening_features(gray, gap.axis, gap.offset, gap.start, gap.end, gap.depth)
    if weights:
        scores = weights.opening.predict(features[None, :])[0]
        index = int(scores.argmax())
        probability = float(scores[index])
        if probability < weights.opening_cut:
            return "unknown", probability
        return ("unknown", "door", "window")[index], probability
    if features[2] > 0.5:
        return "unknown", 0.4
    return ("window" if features[4] > 0.55 else "door"), 0.5


def combine(gray: np.ndarray, parts: list[Stroke], weights: Weights | None) -> list[Wall]:
    rows: list[list[Stroke]] = []
    for stroke in parts:
        if not rows or abs(stroke.offset - rows[-1][0].offset) > max(3, stroke.depth // 2):
            rows.append([])
        rows[-1].append(stroke)
    result = []
    for row in rows:
        sorted_parts = sorted(row, key=lambda item: item.start)
        first = sorted_parts[0]
        end = first.end
        gaps: list[tuple[Stroke, str, float]] = []
        for nxt in sorted_parts[1:]:
            space = nxt.start - end
            if space > max(4, first.depth * 0.65):
                gap = Stroke(first.axis, first.offset, end, nxt.start, first.depth)
                kind, confidence = classify_gap(gray, gap, weights)
                if kind == "unknown" or space > max(gray.shape) * 0.55:
                    result.append(
                        Wall(
                            Stroke(first.axis, first.offset, first.start, end, first.depth),
                            tuple(gaps),
                        )
                    )
                    first = nxt
                    gaps = []
                else:
                    gaps.append((gap, kind, confidence))
            end = max(end, nxt.end)
        result.append(
            Wall(Stroke(first.axis, first.offset, first.start, end, first.depth), tuple(gaps))
        )
    return sorted(result, key=lambda wall: wall.stroke.start - wall.stroke.end)[:128]


def rooms_and_faces(walls: list[Wall], w: int, h: int) -> tuple[list[Polygon], list[float]]:
    network = [wall.stroke.segment(wall.stroke.depth / 2 + 2) for wall in walls]
    spaces = [
        poly
        for poly in polygonize(unary_union(network))
        if poly.area > max(64, w * h * 0.004) and not poly.interiors
    ]
    spaces = sorted(spaces, key=lambda poly: -poly.area)[:32]
    offsets = []
    for segment, wall in zip(network, walls, strict=True):
        stroke = wall.stroke
        sides = set()
        across = 1 - stroke.axis
        for space in spaces:
            if space.boundary.intersection(segment).length < 3:
                continue
            middle = space.representative_point().coords[0][across]
            sides.add(1 if middle > stroke.offset else -1)
        offset = stroke.offset
        if len(sides) == 1:
            offset += (stroke.depth + 1) // 2 if sides.pop() > 0 else -(stroke.depth // 2)
        offsets.append(float(min((w, h)[across], max(0, offset))))
    mapping = {
        (wall.stroke.axis, wall.stroke.offset): offset
        for wall, offset in zip(walls, offsets, strict=True)
    }
    rooms: list[Polygon] = []
    for poly in spaces:
        points = [(mapping.get((1, x), x), mapping.get((0, y), y)) for x, y in poly.exterior.coords]
        if len(points) > 128 or any(x < 0 or y < 0 or x > w or y > h for x, y in points):
            continue
        inner = Polygon(points)
        if (
            inner.is_valid
            and inner.area > 0
            and all(inner.intersection(other).area == 0 for other in rooms)
        ):
            rooms.append(inner)
    return rooms, offsets


def trace(gray: np.ndarray, weights: Weights | None, mask: np.ndarray | None = None) -> Structure:
    if mask is None:
        mask = segmentation(gray, weights)
    walls = [wall for axis in (0, 1) for wall in combine(gray, strokes(mask, axis, False), weights)]
    rooms, offsets = rooms_and_faces(walls, gray.shape[1], gray.shape[0])
    warnings = []
    if not rooms:
        warnings.append("Замкнутые стены не найдены. Проверьте разрывы и масштаб")
    if len(rooms) > 1:
        warnings.append("Проверьте толщину общих стен и границы переходов")
    lines = []
    openings: list[PixelLine] = []
    links = []
    for i, (wall, offset) in enumerate(zip(walls, offsets, strict=True)):
        key = f"w{i}"
        stroke = wall.stroke
        score = float(
            mask[stroke.offset, stroke.start : stroke.end + 1].mean()
            if not stroke.axis
            else mask[stroke.start : stroke.end + 1, stroke.offset].mean()
        )
        lines.append(stroke.line(key, score, "wall", offset=offset))
        for gap, kind, certainty in wall.gaps:
            if len(openings) >= 128:
                break
            opening = gap.line(f"g{len(openings)}", certainty, kind, key, offset)
            line = LineString((opening.start, opening.end))
            adjacent = [j for j, room in enumerate(rooms) if room.boundary.covers(line)]
            if not adjacent:
                warnings.append("Уточните привязку проёмов к стенам")
            openings.append(opening)
            if kind == "door":
                for left, right in combinations(adjacent, 2):
                    links.append((left, right, opening.id))
    if any(opening.kind == "door" for opening in openings):
        warnings.append("Уточните назначение дверей, петли и направления открывания")
    thin = (gray < 150).astype(np.uint8)
    for axis in (0, 1):
        for size in strokes(thin, axis, True):
            if len(lines) >= 512:
                break
            if any(
                wall.stroke.axis == axis
                and abs(size.offset - wall.stroke.offset) < wall.stroke.depth
                for wall in walls
            ):
                continue
            lines.append(size.line(f"d{len(lines)}", 0.5, "dimension"))
    return Structure(
        tuple(lines),
        tuple(openings),
        tuple(tuple(room.exterior.coords) for room in rooms),
        tuple(links[:128]),
        tuple(dict.fromkeys(warnings)),
    )
