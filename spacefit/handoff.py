import argparse
import os
import re
import subprocess
from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter

from spacefit.adapters.archive import digest
from spacefit.config import Settings
from spacefit.domain.model import Identifier
from spacefit.repository.db import Database
from spacefit.repository.handoff import PgCustody
from spacefit.runtime import read_secrets
from spacefit.service.errors import BadInput, Conflict, Forbidden, Missing
from spacefit.service.handoff import Custody


def recipient(path: Path) -> tuple[str, str]:
    with path.open("rb") as source:
        raw = source.read(4097)
    if len(raw) > 4096 or not re.fullmatch(rb"age1(?:pq1)?[a-z0-9]{58,4000}\r?\n?", raw):
        raise ValueError("Нужен один открытый адрес age без комментариев")
    return raw.decode().strip(), sha256(raw).hexdigest()


def encrypt(rows: Iterator[bytes], address: str, target: Path) -> str:
    with (
        target.open("xb") as output,
        subprocess.Popen(
            ["age", "--encrypt", "-r", address],
            env={"PATH": os.environ["PATH"]},
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=subprocess.DEVNULL,
        ) as process,
    ):
        assert process.stdin
        try:
            with process.stdin as incoming:
                for row in rows:
                    incoming.write(row)
            if process.wait(timeout=120):
                raise ValueError("Проверьте адрес age и свободное место")
            os.fsync(output.fileno())
        finally:
            if process.poll() is None:
                process.kill()
    return digest(target)


def transfer(office: Custody, org: str, identifier: str, recipient_path: Path, output: Path) -> str:
    if output.suffix != ".age" or output.exists() or output.is_symlink():
        raise ValueError("Укажите новый файл .age")
    address, checksum = recipient(recipient_path)
    with TemporaryDirectory(dir=output.parent) as directory:
        sealed = Path(directory) / "handoff.age"
        receipt = office.export(
            org, identifier, checksum, lambda rows: encrypt(rows, address, sealed)
        )
        sealed.chmod(0o600)
        os.link(sealed, output)
    return receipt


def main() -> None:
    cli = argparse.ArgumentParser()
    actions = cli.add_subparsers(dest="action", required=True)
    for name in ("export", "suspend", "resume"):
        command = actions.add_parser(name)
        command.add_argument("--org", required=True)
        command.add_argument("--id", required=True)
        if name == "export":
            command.add_argument("--recipient", type=Path, required=True)
            command.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    read_secrets("custody")
    settings = Settings.load()
    org = TypeAdapter(Identifier).validate_python(args.org)
    identifier = TypeAdapter(Identifier).validate_python(args.id)
    if org != settings.tenant:
        cli.error("Организация не совпадает с контуром управления")
    db = Database(settings.dsn)
    try:
        office = PgCustody(db)
        if args.action == "export":
            print(transfer(office, org, identifier, args.recipient, args.output))
        elif args.action == "suspend":
            office.suspend(org, identifier)
            print("Доступ остановлен. Удаление по срокам продолжается.")
        else:
            office.resume(org, identifier)
            print("Обслуживание возобновлено. Нужен новый вход.")
    except (ValueError, Forbidden, Missing, Conflict, BadInput) as error:
        cli.error(str(error))
    except (OSError, subprocess.TimeoutExpired):
        cli.error("Проверьте age, место, права каталога и статус разрешения")
    finally:
        db.close()


if __name__ == "__main__":
    main()
