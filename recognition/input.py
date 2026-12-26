from dataclasses import dataclass
from math import ceil

import cv2 as cv
import numpy as np

from recognition.labels import Reading
from recognition.network import Weights
from recognition.predict import predict
from spacefit.adapters.inspector import ProcessInspector
from spacefit.domain.search import Extraction
from spacefit.domain.vision import Crop
from spacefit.service.errors import BadInput


@dataclass(frozen=True)
class Surface:
    pixels: np.ndarray
    labels: list[Reading] | None


def transform(image: np.ndarray, crop: Crop, labels: list[Reading] | None) -> Surface:
    rotated = np.rot90(image, -crop.rotation // 90)
    h, w = rotated.shape
    x0, y0 = round(w * crop.left), round(h * crop.top)
    x1, y1 = round(w * crop.right), round(h * crop.bottom)
    if min(x1 - x0, y1 - y0) < 24:
        raise BadInput("crop", "Слишком малая область")
    result = rotated[y0:y1, x0:x1].copy()
    if labels is None:
        return Surface(result, None)
    readings = []
    for text, (x, y), confidence in labels:
        height, width = image.shape
        for _ in range(crop.rotation // 90):
            x, y = height - 1 - y, x
            width, height = height, width
        if x0 <= x < x1 and y0 <= y < y1:
            readings.append((text, (x - x0, y - y0), confidence))
    return Surface(result, readings)


def vectors(document: list, crop: Crop) -> Surface:
    width, height, shapes, texts = document
    k = min(720 / max(width, height), 1.0)
    w, h = ceil(k * width), ceil(k * height)
    sheet = np.full((h, w), 255, dtype=np.uint8)
    for points, thickness, fill in shapes:
        if len(points) < 2:
            continue
        coords = np.asarray(points, np.float64) * k
        if np.max(np.abs(coords)) > 100000:
            continue
        path = np.rint(coords).astype(np.int32)
        if fill and len(path) > 2:
            cv.fillPoly(sheet, [path], 0)
        else:
            cv.polylines(sheet, [path], False, 0, max(1, min(48, round(k * thickness))))
    labels = [(text, (k * x, k * y), 1.0) for text, x, y in texts]
    return transform(sheet, crop, labels)


def decode(data: bytes, page: int, crop: Crop, weights: Weights | None) -> Extraction:
    inspector = ProcessInspector()
    if data.startswith(b"%PDF-"):
        document = inspector.vector_page(data, page)
        if document:
            try:
                vector = vectors(document, crop)
            except BadInput:
                vector = None
            if vector:
                result = predict(vector.pixels, weights, vector.labels)
                if result.rooms:
                    return result
    preview = inspector.preview(data, page, False)
    image = cv.imdecode(np.frombuffer(preview, np.uint8), cv.IMREAD_GRAYSCALE)
    if image is None:
        raise BadInput("file", "Не удалось получить растр")
    raster = transform(image, crop, None)
    return predict(raster.pixels, weights)
