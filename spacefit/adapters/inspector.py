import json
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic

import psutil

from spacefit.domain.assets import FileInfo
from spacefit.domain.vision import Crop
from spacefit.service.errors import BadInput, Unavailable


class ProcessInspector:
    def _invoke(self, data: bytes, page: int, edge: int, crop: Crop | None = None) -> bytes:
        command = [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("inspect_file.py")),
            str(page),
            str(edge),
            crop.model_dump_json() if crop else "null",
        ]
        with (
            tempfile.TemporaryDirectory() as work,
            tempfile.TemporaryFile(dir=work) as source,
            tempfile.TemporaryFile(dir=work) as target,
        ):
            source.write(data)
            source.seek(0)
            deadline = monotonic() + 12
            with subprocess.Popen(
                command,
                stdin=source,
                stdout=target,
                stderr=subprocess.DEVNULL,
                env={"TMPDIR": work},
                cwd=work,
            ) as proc:
                try:
                    monitor = psutil.Process(proc.pid)
                    while proc.poll() is None:
                        if monotonic() > deadline or monitor.memory_info().rss > 768 * 1024**2:
                            raise Unavailable("Превышен лимит ресурсов при чтении файла")
                        try:
                            proc.wait(timeout=0.05)
                        except subprocess.TimeoutExpired:
                            continue
                except psutil.NoSuchProcess:
                    proc.wait(timeout=1)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                if proc.returncode or not 0 < target.tell() <= 20 * 1024**2:
                    raise BadInput(
                        "file",
                        "Проверьте PDF, PNG или JPEG. До 80 страниц и 24 Мп на страницу, без пароля.",
                    )
                target.seek(0)
                return target.read()

    def logo(self, data: bytes) -> bytes:
        if not data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
            raise BadInput("image", "Выберите логотип PNG или JPEG")
        try:
            return self._invoke(data, 0, -2)
        except BadInput as exc:
            raise BadInput(
                "image", "Проверьте логотип. Нужен статичный PNG или JPEG до 4 Мп."
            ) from exc

    def vector_page(self, data: bytes, page: int) -> list | None:
        if not data.startswith(b"%PDF-"):
            return None
        return json.loads(self._invoke(data, page, -1))

    def inspect(self, data: bytes) -> FileInfo:
        mime, pages = json.loads(self._invoke(data, -1, 0))
        return FileInfo(mime=mime, pages=pages)

    def cropped(self, data: bytes, page: int, crop: Crop) -> bytes:
        return self._invoke(data, page, 2048, crop)

    def preview(self, data: bytes, page: int, thumb: bool) -> bytes:
        return self._invoke(data, page, 240 if thumb else 2048)
