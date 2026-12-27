from typing import Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from spacefit.domain.model import Identifier, Value
from spacefit.domain.quality import Digest
from spacefit.domain.search import Scope


class Stored(Value):
    org: Identifier
    project: Identifier
    key: str = Field(
        pattern=r"^(assets/[a-zA-Z0-9_-]{1,80}|layers/[a-zA-Z0-9_-]{1,80}/[a-f0-9]{64}\.json|exports/[a-zA-Z0-9_-]{1,80}\.pdf|imports/[a-zA-Z0-9_-]{1,80})$"
    )
    mime: Literal[
        "application/pdf", "image/png", "image/jpeg", "application/zip", "application/json"
    ]
    sha256: Digest | None
    size: int | None = Field(default=None, ge=1, le=32 * 1024**2)

    @property
    def scope(self) -> Scope:
        return Scope(org=self.org, project=self.project, actor="recovery")


class Inventory(Value):
    at: AwareDatetime
    database: str
    server: int
    changes: dict[str, Digest]
    counts: dict[str, int]
    files: tuple[Stored, ...]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if len({(r.org, r.project, r.key) for r in self.files}) != len(self.files):
            raise ValueError("Повтор ключа резервирования")
        if not self.changes or not self.counts.get("organizations"):
            raise ValueError("Источник не содержит рабочих организаций")
        return self


class Archive(Value):
    version: Literal[1] = 1
    snapshot: Inventory
    dump: Digest
    object_hashes: tuple[Digest, ...]

    @model_validator(mode="after")
    def complete(self) -> Self:
        if len(self.object_hashes) != len(self.snapshot.files):
            raise ValueError("Не все файлы вошли в комплект")
        for file, digest in zip(self.snapshot.files, self.object_hashes, strict=True):
            if file.sha256 and file.sha256 != digest:
                raise ValueError("Содержимое файла не согласовано с базой")
        return self


class Receipt(Value):
    action: Literal["backup", "restore", "verify"]
    sha256: Digest
    at: AwareDatetime
    objects: int
    migrations: int
    elapsed_seconds: float
    bytes: int
