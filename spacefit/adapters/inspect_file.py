import io
import json
import resource
import sys
import warnings
from math import ceil, isfinite


def limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (8, 9))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))


def check_size(width: float, height: float) -> None:
    if not (
        isfinite(width)
        and isfinite(height)
        and 0 < width <= 20000
        and 0 < height <= 20000
        and width * height <= 24_000_000
    ):
        raise ValueError("size")


def vector(data: bytes, page: int) -> bytes:
    import re

    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTContainer, LTCurve, LTTextLine
    from pdfminer.pdfparser import PDFSyntaxError

    shapes = []
    labels = []
    try:
        sheet = next(
            extract_pages(
                io.BytesIO(data), page_numbers=[page], laparams=LAParams(detect_vertical=True)
            )
        )
    except (StopIteration, PDFSyntaxError):
        return b"null"
    pending = list(sheet)
    count = 0
    while pending:
        part = pending.pop()
        if isinstance(part, LTTextLine):
            text = part.get_text().strip().replace(" ", "")
            match = re.fullmatch(r"(\d{1,5}(?:[.,]\d{1,3})?)(?:mm|cm|m|мм|см|м)?", text, re.I)
            if match:
                labels.append(
                    (match[1], (part.x0 + part.x1) / 2, sheet.height - (part.y0 + part.y1) / 2)
                )
        elif isinstance(part, LTCurve):
            points = [(x, sheet.height - y) for x, y in part.pts]
            count += len(points)
            if count > 30000:
                return b"null"
            shapes.append((points, max(0, part.linewidth or 0), bool(part.fill)))
        elif isinstance(part, LTContainer):
            pending.extend(part)
        if len(pending) > 50000 or len(labels) > 4096:
            return b"null"
    if len(shapes) < 3:
        return b"null"
    return json.dumps([sheet.width, sheet.height, shapes, labels], allow_nan=False).encode()


def run(data: bytes, page: int, edge: int, crop: dict | None = None) -> bytes:
    import pypdfium2 as pdf
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = 24_000_000
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    if data.startswith(b"%PDF-"):
        with pdf.PdfDocument(data) as document:
            if not 1 <= len(document) <= 80:
                raise ValueError("pages")
            sizes = [document.get_page_size(i) for i in range(len(document))]
            for width, height in sizes:
                check_size(width, height)
            if page < 0:
                return json.dumps(
                    ["application/pdf", [[ceil(w), ceil(h)] for w, h in sizes]]
                ).encode()
            if page >= len(document):
                raise ValueError("page")
            if edge == -1:
                return vector(data, page)
            sheet = document[page]
            raster = sheet.render(scale=edge / max(sizes[page]))
            image = raster.to_pil().copy()
            sheet.close()
    else:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as source:
            check_size(*source.size)
            if getattr(source, "n_frames", 1) != 1 or page > 0:
                raise ValueError("image")
            if edge == -2 and source.width * source.height > 4_000_000:
                raise ValueError("logo")
            mime = Image.MIME[source.format or ""]
            image = ImageOps.exif_transpose(source)
            image.load()
            if page < 0:
                return json.dumps([mime, [list(image.size)]]).encode()
            if edge == -2:
                image = image.convert("RGBA")
                image.thumbnail((256, 256), Image.Resampling.LANCZOS)
                image.info.clear()
                stream = io.BytesIO()
                image.save(stream, format="PNG")
                return stream.getvalue()
            image.thumbnail((edge, edge))
    if crop:
        image = image.rotate(-crop["rotation"], expand=True)
        left, right = [round(crop[k] * image.width) for k in ("left", "right")]
        top, bottom = [round(crop[k] * image.height) for k in ("top", "bottom")]
        image = image.crop((left, top, right, bottom))
        image.info.clear()
    stream = io.BytesIO()
    image.convert("RGB").save(stream, format="PNG")
    return stream.getvalue()


if __name__ == "__main__":
    limits()
    result = run(
        sys.stdin.buffer.read(),
        int(sys.argv[1]),
        int(sys.argv[2]),
        json.loads(sys.argv[3]) if len(sys.argv) > 3 else None,
    )
    sys.stdout.buffer.write(result)
