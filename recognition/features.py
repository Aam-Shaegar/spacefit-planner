import cv2 as cv
import numpy as np


def ink(image: np.ndarray) -> np.ndarray:
    return 1 - image.astype(np.float32) / 255


def wall_features(image: np.ndarray) -> np.ndarray:
    black = ink(image)
    horizontal = cv.morphologyEx(black, cv.MORPH_OPEN, np.ones((1, 13), np.uint8))
    vertical = cv.morphologyEx(black, cv.MORPH_OPEN, np.ones((13, 1), np.uint8))
    return np.stack(
        (
            black,
            cv.blur(black, (3, 3)),
            cv.blur(black, (7, 7)),
            cv.blur(black, (13, 13)),
            cv.blur(black, (19, 1)),
            cv.blur(black, (1, 19)),
            cv.blur(black, (5, 17)),
            cv.blur(black, (17, 5)),
            horizontal,
            vertical,
            cv.blur(horizontal, (3, 5)),
            cv.blur(vertical, (5, 3)),
        ),
        axis=-1,
    )


def opening_features(
    image: np.ndarray, axis: int, offset: int, start: int, end: int, thickness: int
) -> np.ndarray:
    plane = image if axis == 0 else image.T
    left, right = sorted((start, end))
    r = max(3, thickness)
    span = max(1, right - left)
    large = max(5, min(span // 2, 40))

    def crop(a: int, b: int, radius: int) -> np.ndarray:
        values = plane[max(0, offset - radius) : offset + radius + 1, max(0, a) : b]
        return ink(values) if values.size else np.zeros((1, 1), dtype=np.float32)

    center = crop(left + span // 8, right - span // 8, r)
    near = crop(left, right, large)
    before = crop(left - 2 * r, left, r)
    after = crop(right, right + 2 * r, r)
    dark = center.mean(axis=1)
    return np.asarray(
        [
            span / max(image.shape),
            r / span,
            center.mean(),
            center.std(),
            dark.max(),
            np.mean(dark > 0.35),
            near.mean(),
            near.std(),
            before.mean(),
            after.mean(),
        ],
        dtype=np.float32,
    )


def glyph(binary: np.ndarray, cap_height: int) -> np.ndarray:
    points = cv.findNonZero(binary)
    if points is None:
        raise ValueError("Пустой знак")
    x, y, w, h = cv.boundingRect(points)
    patch = binary[y : y + h, x : x + w]
    if h < 0.58 * cap_height:
        patch = cv.copyMakeBorder(patch, cap_height - h, 0, 0, 0, cv.BORDER_CONSTANT, value=0)
    symbol = cv.resize(patch, (12, 16), interpolation=cv.INTER_AREA)
    return symbol.reshape(-1).astype(np.float32) / 255


def scale_image(gray: np.ndarray, edge: int = 720) -> np.ndarray:
    if gray.ndim != 2 or min(gray.shape) < 24 or gray.dtype != np.uint8 or gray.size > 24_000_000:
        raise ValueError("Неверный размер растра")
    k = min(1.0, edge / max(gray.shape))
    if k == 1:
        return gray
    return cv.resize(gray, None, fx=k, fy=k, interpolation=cv.INTER_AREA)
