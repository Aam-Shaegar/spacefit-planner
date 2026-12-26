from typing import Literal

from spacefit.domain.model import Identifier, Value


class FileInfo(Value):
    mime: Literal["application/pdf", "image/png", "image/jpeg"]
    pages: tuple[tuple[int, int], ...]


class Asset(FileInfo):
    id: Identifier
    size: int
    sha256: str
