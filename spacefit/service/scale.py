from math import ceil, hypot
from statistics import median

from shapely import LineString, Polygon

from spacefit.domain.model import Calibration, Door, PlanRevision, Point, Room, Segment
from spacefit.domain.search import Extraction, PixelLine
from spacefit.domain.vision import Control, Measurements, ScaleEstimate


def difference(a: float, b: float) -> float:
    return abs(a - b) / min(a, b)


def _alignment(line: PixelLine) -> int:
    return int(abs(line.start[1] - line.end[1]) > abs(line.start[0] - line.end[0]))


def _labels(result: Extraction, values: Measurements, scales: list[float | None]) -> list[str]:
    reasons = []
    lines = {line.id: line for line in result.lines}
    if set(values.choices) - {label.id for label in result.labels}:
        reasons.append("Обновите список подписей")
    for label in result.labels:
        choice = values.choices.get(label.id)
        if choice and choice.ignored:
            continue
        if (
            not choice
            or not choice.unit
            or not choice.line_id
            or choice.line_id not in label.line_ids
        ):
            reasons.append(f"Уточните отрезок и единицу для «{label.text}»")
            continue
        line = lines[choice.line_id]
        axis = _alignment(line)
        scale = scales[axis]
        try:
            value = (
                float(label.text.replace(",", ".")) * {"m": 1000, "cm": 10, "mm": 1}[choice.unit]
            )
        except ValueError:
            value = 0
        if not 0 < value <= 100000:
            reasons.append("Уточните чтение подписи")
        elif (
            scale
            and difference(value, scale * abs(line.start[axis] - line.end[axis])) > 0.01 + 1e-10
        ):
            reasons.append(f"Размер «{label.text}» расходится с контрольным отрезком")
    return reasons


def _uncertainty(mark: Control, scale: float, span: float) -> float:
    low = (mark.length_mm - mark.accuracy_mm) / (mark.pixels + 2 * mark.endpoint_px)
    high = (mark.length_mm + mark.accuracy_mm) / (mark.pixels - 2 * mark.endpoint_px)
    return span * max(abs(scale - low), abs(high - scale)) + scale * mark.endpoint_px


class ScaleCalibrator:
    def fit(self, values: Measurements, result: Extraction | None = None) -> ScaleEstimate:
        reasons = []
        if values.perspective or (result and result.perspective):
            reasons.append("Нужен прямой снимок без перспективного искажения")
        scales: list[float | None] = []
        errors = []
        for axis in (0, 1):
            marks = [mark for mark in values.marks if mark.axis == axis]
            if not marks:
                reasons.append("Укажите две точки и длину по оси " + ("X" if axis == 0 else "Y"))
                scales.append(None)
                continue
            if any(
                abs(m.start[1 - axis] - m.end[1 - axis]) > max(1, m.pixels * 0.01) for m in marks
            ):
                reasons.append("Проверьте направление отрезка по оси " + "XY"[axis])
            measured = [m.length_mm / m.pixels for m in marks]
            scale = median(measured)
            scales.append(scale)
            if difference(min(measured), max(measured)) > 0.01 + 1e-10:
                reasons.append("Противоречивые длины по оси " + "XY"[axis])
            span = (
                (result.width_px, result.height_px)[axis]
                if result
                else max(m.pixels for m in marks)
            )
            errors.append(max(_uncertainty(m, scale, span) for m in marks))
        if result:
            if any(
                x > result.width_px or y > result.height_px
                for m in values.marks
                for x, y in (m.start, m.end)
            ):
                reasons.append("Точка за пределами выбранной области")
            reasons.extend(_labels(result, values, scales))
            if not result.rooms or any(
                not Polygon(room).is_valid or Polygon(room).area <= 0 for room in result.rooms
            ):
                reasons.append("Нет замкнутого контура. Перенесите стены вручную")
        x, y = scales
        delta = None
        calibration = None
        if x and y:
            delta = difference(x, y)
            if delta > 0.01 + 1e-10:
                reasons.append("Масштаб по осям расходится более чем на 1%")
            if result and result.rooms:
                area = sum(Polygon(room).area * x * y for room in result.rooms) / 1e6
                if values.area and abs(area - values.area) > 0.05 * values.area:
                    reasons.append("Площадь расходится с указанной более чем на 5%")
                points = [p for room in result.rooms for p in room]
                origin = (min(p[0] for p in points), max(p[1] for p in points))
            else:
                origin = (0.0, 0.0)
            calibration = Calibration(x_mm_px=x, y_mm_px=y, origin_px=origin)
        tolerance = ceil(hypot(*errors)) if x and y else None
        if tolerance and tolerance > 5000:
            reasons.append("Возьмите более длинные контрольные отрезки")
        return ScaleEstimate(
            status="needs_measurement" if reasons else "ready",
            x_mm_px=x,
            y_mm_px=y,
            divergence=delta,
            tolerance_mm=tolerance,
            reasons=tuple(dict.fromkeys(reasons)),
            calibration=None if reasons else calibration,
        )


def proposal(
    result: Extraction, estimate: ScaleEstimate, identifier: str, source: str
) -> PlanRevision:
    scale = estimate.calibration
    if not scale or not result.rooms or estimate.tolerance_mm is None:
        raise ValueError("Проверьте масштаб и контуры")

    def transform(point: tuple[float, float]) -> Point:
        return (
            round((point[0] - scale.origin_px[0]) * scale.x_mm_px),
            round((scale.origin_px[1] - point[1]) * scale.y_mm_px),
        )

    rooms = tuple(
        Room(
            id="living" if i == 0 else f"room-{i}",
            name=f"Комната {i + 1}",
            outline=tuple(transform(v) for v in room),
        )
        for i, room in enumerate(result.rooms)
    )
    doors: list[Door] = []
    windows = []
    for opening in result.openings:
        start, end = transform(opening.start), transform(opening.end)
        if start == end or not any(
            Polygon(r.outline).boundary.covers(LineString([start, end])) for r in rooms
        ):
            continue
        if opening.kind == "window":
            windows.append(Segment(id=opening.id, start=start, end=end))
        else:
            doors.append(
                Door(
                    id=("entrance", "balcony")[len(doors)] if len(doors) < 2 else opening.id,
                    start=start,
                    end=end,
                    swing=0,
                )
            )
    return PlanRevision(
        id=identifier,
        type_id=identifier,
        title="Мой план",
        rooms=rooms,
        doors=tuple(doors),
        windows=tuple(windows),
        source="pdf" if source == "application/pdf" else "scan",
        tolerance_mm=estimate.tolerance_mm,
        calibration=scale,
        extractor=result.version,
    )
