import cv2 as cv
import numpy as np

from recognition.features import scale_image
from recognition.labels import Reading, associate, scan
from recognition.network import Weights
from recognition.trace import trace
from spacefit.domain.search import Extraction


def perspective(gray: np.ndarray) -> bool:
    edge = max(gray.shape)
    lines = cv.HoughLinesP(
        cv.Canny(gray, 80, 185),
        1,
        np.pi / 360,
        max(25, edge // 10),
        minLineLength=max(24, edge // 4),
        maxLineGap=6,
    )
    if lines is None:
        return False
    return any(
        min(abs(a - c), abs(b - d)) > 0.018 * max(abs(a - c), abs(b - d))
        for a, b, c, d in lines[:, 0]
    )


def predict(
    image: np.ndarray,
    weights: Weights | None,
    readings: list[Reading] | None = None,
    mask: np.ndarray | None = None,
) -> Extraction:
    gray = scale_image(image)
    if readings is not None and image.shape != gray.shape:
        raise ValueError("Векторная страница должна быть в рабочем масштабе")
    geometry = trace(gray, weights, mask)
    notes = list(geometry.warnings)
    if readings is None and weights:
        readings = scan(gray, geometry.lines, weights)
        method = "raster"
    else:
        method = "vector" if readings is not None else "baseline"
    labels = associate(readings or [], geometry.lines)
    if any(len(label.line_ids) != 1 or label.confidence < 0.9 for label in labels):
        notes.append("Проверьте подписи и единицы измерения")
    skew = perspective(gray)
    if skew:
        notes.append("Видно отклонение от осей. Проверьте перспективу")
    return Extraction(
        width_px=gray.shape[1],
        height_px=gray.shape[0],
        lines=geometry.lines,
        openings=geometry.openings,
        rooms=geometry.rooms,
        labels=labels,
        version=weights.version if weights else "morphology-1",
        method=method,
        warnings=tuple(notes),
        perspective=skew,
        transitions=geometry.transitions,
    )
