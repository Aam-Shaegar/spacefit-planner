import re
import stat
import struct
import zlib
from hashlib import sha256
from io import BytesIO
from typing import Protocol
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from spacefit.domain.assets import Asset
from spacefit.domain.catalog import Drawing, RowIssue
from spacefit.domain.search import Job, Scope
from spacefit.service.assets import MAX_FILE, Inspector
from spacefit.service.errors import BadInput
from spacefit.service.ports import BlobStore

MAX_ZIP = 32 * 1024**2
MIMES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}


class DrawingStore(Protocol):
    def schedule(self, scope: Scope, batch: str, digest: str, count: int) -> str: ...
    def pending(self, job: Job) -> tuple[str, set[str], dict | None]: ...
    def save(self, job: Job, items: list[Drawing], errors: list[RowIssue]) -> dict: ...


def members(data: bytes) -> list[tuple[str, str, ZipInfo]]:
    if len(data) < 22 or len(data) > MAX_ZIP or data[-22:-18] != b"PK\x05\x06":
        raise BadInput("archive", "Выберите ZIP без комментария до 32 МБ")
    disk, start, part, count, size, offset, comment = struct.unpack("<HHHHIIH", data[-18:])
    if (
        disk
        or start
        or part != count
        or not 1 <= count <= 100
        or size > 65536
        or comment
        or offset + size != len(data) - 22
    ):
        raise BadInput("archive", "Нужно 1–100 файлов в одном ZIP")
    result = []
    total = 0
    names = set()
    try:
        with ZipFile(BytesIO(data)) as archive:
            for entry in archive.infolist():
                match = re.fullmatch(
                    r"([a-zA-Z0-9_-]{1,80})\.(pdf|png|jpe?g)", entry.orig_filename, re.I | re.ASCII
                )
                if (
                    not match
                    or match[1] in names
                    or stat.S_IFMT(entry.external_attr >> 16) not in {0, stat.S_IFREG}
                ):
                    raise BadInput(
                        "archive",
                        "Каждый файл должен называться по типу квартиры, например p17.pdf. Без папок, ссылок и повторов",
                    )
                total += entry.file_size
                if (
                    entry.flag_bits & 1
                    or entry.compress_type not in {ZIP_DEFLATED, ZIP_STORED}
                    or not 0 < entry.file_size <= MAX_FILE
                    or total > 100 * 1024**2
                    or entry.file_size > 200 * max(1, entry.compress_size)
                ):
                    raise BadInput("archive", "Недопустимый размер, сжатие или пароль в архиве")
                names.add(match[1])
                result.append((match[1], MIMES[match[2].lower()], entry))
    except (BadZipFile, UnicodeError, NotImplementedError, ValueError) as error:
        raise BadInput("archive", "Проверьте содержимое ZIP") from error
    if len(result) != count:
        raise BadInput("archive", "Число файлов не совпадает с заявленным")
    return result


class DrawingImport:
    def __init__(self, repo: DrawingStore, store: BlobStore, inspector: Inspector):
        self.repo = repo
        self.store = store
        self.inspector = inspector

    def start(self, scope: Scope, data: bytes) -> str:
        entries = members(data)
        key = uuid4().hex
        name = "imports/" + key
        self.store.put(scope, name, data, "application/zip")
        try:
            return self.repo.schedule(scope, key, sha256(data).hexdigest(), len(entries))
        except Exception:
            self.store.delete(scope, name)
            raise

    def run(self, job: Job) -> dict:
        name = "imports/" + job.payload["batch"]
        digest, known, result = self.repo.pending(job)
        if result is None:
            data = self.store.read(job.scope, name)
            if sha256(data).hexdigest() != digest:
                raise BadInput("archive", "Архив повреждён")
            valid = []
            errors = []
            try:
                with ZipFile(BytesIO(data)) as archive:
                    for number, (type_id, mime, entry) in enumerate(members(data), 1):
                        try:
                            if type_id not in known:
                                raise BadInput("typeId", "Тип не найден в остатках")
                            with archive.open(entry) as source:
                                raw = source.read(MAX_FILE + 1)
                            if len(raw) != entry.file_size:
                                raise BadInput("file", "Неверный размер")
                            info = self.inspector.inspect(raw)
                            if info.mime != mime:
                                raise BadInput("mime", "Расширение не соответствует формату")
                        except BadInput as error:
                            errors.append(
                                RowIssue(row=number, field=type_id, reason=str(error)[:128])
                            )
                            continue
                        except (BadZipFile, EOFError, NotImplementedError, zlib.error) as error:
                            errors.append(
                                RowIssue(
                                    row=number,
                                    field=type_id,
                                    reason=f"Ошибка чтения {type(error).__name__}",
                                )
                            )
                            continue
                        asset = Asset(
                            id=uuid4().hex,
                            size=len(raw),
                            sha256=sha256(raw).hexdigest(),
                            **info.model_dump(),
                        )
                        valid.append(Drawing(type_id=type_id, asset=asset))
                        self.store.put(job.scope, "assets/" + asset.id, raw, asset.mime)
                result = self.repo.save(job, valid, errors)
            except Exception:
                for drawing in valid:
                    self.store.delete(job.scope, "assets/" + drawing.asset.id)
                raise
        self.store.delete(job.scope, name)
        return result
