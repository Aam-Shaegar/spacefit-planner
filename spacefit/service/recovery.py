from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Protocol

from spacefit.domain.recovery import Inventory, Receipt, Stored
from spacefit.domain.search import Scope


class SnapshotDatabase(Protocol):
    def snapshot(self, path: Path) -> Inventory: ...
    def empty(self) -> None: ...
    def restore(self, path: Path, expected: Inventory, keep_shares: bool) -> None: ...


class SnapshotFiles(Protocol):
    def read(self, scope: Scope, key: str) -> bytes: ...
    def put(self, scope: Scope, key: str, data: bytes, content_type: str) -> None: ...
    def empty(self) -> None: ...


class Vault(Protocol):
    def seal(
        self,
        path: Path,
        recipient: Path,
        state: Inventory,
        dump: Path,
        read: Callable[[Stored], bytes],
    ) -> str: ...
    def unpack(
        self,
        path: Path,
        identity: Path,
        expected: str,
        dump: Path,
        restore: Callable[[Stored, bytes], None] | None,
    ) -> Inventory: ...


def transfer(
    scratch: Path,
    archive: Vault,
    path: Path,
    key: Path,
    *,
    expected: str | None = None,
    db: SnapshotDatabase | None = None,
    files: SnapshotFiles | None = None,
    keep_shares: bool = False,
) -> Receipt:
    start = monotonic()
    if (files is None) != (db is None):
        raise ValueError("База и бакет восстанавливаются совместно")
    if keep_shares and (not db or not expected):
        raise ValueError("Сохранение ссылок допустимо только при восстановлении")

    def read(entry: Stored) -> bytes:
        assert files
        return files.read(entry.scope, entry.key)

    def put(entry: Stored, data: bytes) -> None:
        assert files
        files.put(entry.scope, entry.key, data, entry.mime)
        if read(entry) != data:
            raise ValueError("После восстановления не совпало содержимое файла")

    with TemporaryDirectory(dir=scratch) as root:
        dump = Path(root) / "database.dump"
        if expected is None:
            if not db or not files:
                raise ValueError("Не указан источник копии")
            state = db.snapshot(dump)
            checksum = archive.seal(path, key, state, dump, read)
        else:
            if db and files:
                db.empty()
                files.empty()
            state = archive.unpack(path, key, expected, dump, put if db else None)
            checksum = expected
            if db:
                db.restore(dump, state, keep_shares)
    return Receipt(
        action="backup" if expected is None else "restore" if db else "verify",
        sha256=checksum,
        at=state.at,
        objects=len(state.files),
        migrations=len(state.changes),
        elapsed_seconds=round(monotonic() - start, 3),
        bytes=path.stat().st_size,
    )
