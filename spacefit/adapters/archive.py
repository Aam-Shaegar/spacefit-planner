import os
import shutil
import subprocess
import tarfile
from collections.abc import Callable
from hashlib import file_digest, sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from spacefit.domain.recovery import Archive, Inventory, Stored


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def age(*args: str) -> None:
    run = subprocess.run(
        ["age", *args],
        env={"PATH": os.environ["PATH"]},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=5400,
        check=False,
    )
    if run.returncode:
        raise ValueError(
            "Не удалось обработать защищённый архив. Проверьте получателя, ключ и свободное место"
        )


def add(tar: tarfile.TarFile, key: str, data: bytes) -> None:
    metadata = tarfile.TarInfo(key)
    metadata.size = len(data)
    metadata.mode = 0o600
    tar.addfile(metadata, BytesIO(data))


def member(tar: tarfile.TarFile, item: tarfile.TarInfo, limit: int) -> bytes:
    if item.size < 1 or item.size > limit:
        raise ValueError("Недопустимый размер элемента копии")
    stream = tar.extractfile(item)
    if not stream:
        raise ValueError("Не удалось прочитать элемент архива")
    with stream:
        return stream.read()


def blob(index: int) -> str:
    return f"files/{index:010d}"


class ProtectedArchive:
    def seal(
        self,
        path: Path,
        recipient: Path,
        state: Inventory,
        dump: Path,
        read: Callable[[Stored], bytes],
    ) -> str:
        if path.exists() or path.suffix != ".age":
            raise ValueError("Нужен новый файл с расширением .age")
        records = []
        plain = dump.with_name("source.tar")
        with tarfile.open(plain, "x") as tar:
            tar.add(dump, arcname="database.dump", recursive=False)
            for index, entry in enumerate(state.files):
                value = read(entry)
                checksum = sha256(value).hexdigest()
                if (
                    not 0 < len(value) <= 32 * 1024**2
                    or (entry.size and len(value) != entry.size)
                    or (entry.sha256 and entry.sha256 != checksum)
                ):
                    raise ValueError("Не удалось подтвердить объект снимка")
                add(tar, blob(index), value)
                records.append(checksum)
            archive = Archive(snapshot=state, dump=digest(dump), object_hashes=tuple(records))
            add(tar, "manifest.json", archive.model_dump_json(by_alias=True).encode())
        with TemporaryDirectory(dir=path.parent) as directory:
            sealed = Path(directory) / "sealed.age"
            age("--encrypt", "-R", str(recipient), "-o", str(sealed), str(plain))
            sealed.chmod(0o600)
            fingerprint = digest(sealed)
            with sealed.open("rb") as source:
                os.fsync(source.fileno())
            os.link(sealed, path)
        return fingerprint

    def unpack(
        self,
        path: Path,
        identity: Path,
        expected: str,
        dump: Path,
        restore: Callable[[Stored, bytes], None] | None,
    ) -> Inventory:
        if digest(path) != expected:
            raise ValueError("Хеш архива не совпадает с доверенной квитанцией")
        plain = dump.with_name("restored.tar")
        age("--decrypt", "-i", str(identity), "-o", str(plain), str(path))
        with tarfile.open(plain, "r:") as tar:
            entries = tar.getmembers()
            if (
                len(entries) < 2
                or entries[0].name != "database.dump"
                or entries[-1].name != "manifest.json"
                or any(not entry.isfile() or entry.issparse() for entry in entries)
            ):
                raise ValueError("Недопустимая структура копии")
            archive = Archive.model_validate_json(member(tar, entries[-1], 256 * 1024**2))
            files = archive.snapshot.files
            if len(entries) != len(files) + 2 or any(
                e.name != blob(i) for i, e in enumerate(entries[1:-1])
            ):
                raise ValueError("Нарушена нумерация объектов")
            stream = tar.extractfile(entries[0])
            if not stream:
                raise ValueError("Не найден снимок базы")
            with stream, dump.open("xb") as target:
                shutil.copyfileobj(stream, target)
            if digest(dump) != archive.dump:
                raise ValueError("Контрольная сумма базы не совпала")
            for i, checksum in enumerate(archive.object_hashes):
                value = member(tar, entries[i + 1], 32 * 1024**2)
                if sha256(value).hexdigest() != checksum or (
                    files[i].size and files[i].size != len(value)
                ):
                    raise ValueError("Не удалось подтвердить элемент архива")
            if restore:
                for i, item in enumerate(files):
                    restore(item, member(tar, entries[i + 1], 32 * 1024**2))
            return archive.snapshot
