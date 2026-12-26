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


def run(data: bytes, page: int, edge: int) -> bytes:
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
            sheet = document[page]
            raster = sheet.render(scale=edge / max(sizes[page]))
            image = raster.to_pil().copy()
            sheet.close()
    else:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as source:
            check_size(*source.size)
            if getattr(source, "n_frames", 1) != 1 or page > 0:
                raise ValueError("image")
            mime = Image.MIME[source.format or ""]
            image = ImageOps.exif_transpose(source)
            image.load()
            if page < 0:
                return json.dumps([mime, [list(image.size)]]).encode()
            image.thumbnail((edge, edge))
    stream = io.BytesIO()
    image.convert("RGB").save(stream, format="PNG")
    return stream.getvalue()


if __name__ == "__main__":
    limits()
    result = run(sys.stdin.buffer.read(), int(sys.argv[1]), int(sys.argv[2]))
    sys.stdout.buffer.write(result)
