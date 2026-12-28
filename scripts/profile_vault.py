import json
import os
import re
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import ProgrammingError
from pydantic import Field

from scripts.company_stack import Stack
from scripts.connections import NAMES, unique, validate
from scripts.install_config import (
    Customer,
    Installation,
    Strict,
    certificate_bundle,
    layout,
    persist,
    private_bytes,
    public_bundle,
    read_profile,
    secure_directory,
)
from scripts.local import environment
from scripts.model_routes import KEY, ROUTES

LIMIT = 8 * 1024 * 1024
MOUNTS = ("api", "worker", "owner", "management", "grants")
CONTACT = "SPACEFIT_CONTACT_KEY"
ENROLLMENT = "SPACEFIT_ENROLLMENT_KEY"
DATABASE = "SPACEFIT_DATABASE_URL"


class Packet(Strict):
    format: Literal[1]
    app: Installation = Field(repr=False)
    files: dict[str, dict[str, str]] = Field(repr=False)
    authority: str = Field(max_length=1048576, repr=False)

    def inputs(self) -> Customer:
        api = self.files["api"]
        worker = self.files["worker"]
        owner = conninfo_to_dict(self.files["owner"][DATABASE])
        runtime = conninfo_to_dict(api[DATABASE])
        return Customer.model_validate(
            {
                "origin": self.app.origin,
                "admin": self.app.admin,
                "workers": self.app.workers,
                "trusted_proxies": self.app.trusted_proxies,
                "database": {
                    "host": owner["host"],
                    "port": int(str(owner["port"])),
                    "name": owner["dbname"],
                    "owner": owner["user"],
                    "owner_password": owner["password"],
                    "runtime": self.app.runtime,
                    "runtime_password": runtime["password"],
                    "reader": self.app.reader,
                    "custodian": self.app.custodian,
                },
                "storage": {
                    "endpoint": self.app.bucket_url,
                    "bucket": self.app.bucket,
                    "region": self.app.region,
                    "access": api["SPACEFIT_S3_ACCESS"],
                    "secret": api["SPACEFIT_S3_SECRET"],
                    "worker_access": worker["SPACEFIT_S3_ACCESS"],
                    "worker_secret": worker["SPACEFIT_S3_SECRET"],
                },
                "email": {
                    "host": self.app.smtp_host,
                    "port": self.app.smtp_port,
                    "username": self.app.smtp_user,
                    "sender": self.app.smtp_from,
                    "password": api["SPACEFIT_SMTP_PASSWORD"],
                },
            }
        )

    def materialize(
        self, customer: Customer, bundle: str, port: int, subnet: str | None
    ) -> tuple[Installation, dict[str, dict | str]]:
        profile, files = layout(
            self.app.org,
            self.app.name,
            port,
            mode=self.app.mode,
            customer=customer,
            subnet=subnet,
            bundle=bundle,
        )
        profile = profile.model_copy(update={"project": self.app.project, "restored": True})
        api, worker = files["api.json"], files["worker.json"]
        if not isinstance(api, dict) or not isinstance(worker, dict):
            raise ValueError
        original = self.files["api"]
        api[CONTACT] = worker[CONTACT] = original[CONTACT]
        api[ENROLLMENT] = original[ENROLLMENT]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{54}", api[CONTACT]):
            raise ValueError
        Fernet(api[ENROLLMENT])
        for name in (KEY, ROUTES):
            if name in self.files["worker"]:
                worker[name] = self.files["worker"][name]
        for key in NAMES.values():
            if key in original:
                api[key] = original[key]
                if key == NAMES["crm"]:
                    worker[key] = original[key]
        records = {
            name: json.loads(api.get(key, "[]"), object_pairs_hook=unique)
            for name, key in NAMES.items()
        }
        validate(profile.org, {"api": api, "worker": worker}, records)
        return profile, files

    def checked(self, *, reuse_authority: bool = True) -> Customer:
        if (
            self.app.mode == "development"
            or self.app.access != "access"
            or self.app.previous_access
            or not self.app.restored
        ):
            raise ValueError
        customer = self.inputs()
        if self.authority and reuse_authority:
            public_bundle(self.authority.encode("ascii"))
        app, files = self.materialize(customer, self.authority, self.app.port, self.app.subnet)
        expected = {name + ".json": payload for name, payload in self.files.items()}
        if app != self.app or files.pop("authority.pem", "") != self.authority or files != expected:
            raise ValueError
        return customer


def transform(data: bytes, *options: str) -> bytes:
    try:
        job = subprocess.run(
            ["age", *options],
            check=True,
            env=environment(),
            capture_output=True,
            input=data,
            timeout=30,
        )
    except FileNotFoundError:
        raise ValueError("Установите age и добавьте его в PATH") from None
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Проверьте архив и ключ для age") from None
    if not job.stdout or len(job.stdout) > LIMIT:
        raise ValueError("Размер профиля вне допустимых пределов")
    return job.stdout


def snapshot(stack: Stack) -> Packet:
    if stack.local or (stack.root / "switch.json").exists():
        raise ValueError("Нужен действующий профиль внешних служб без незавершённых изменений")
    if read_profile(stack.root.parent, stack.app.org) != stack.app:
        raise ValueError("Профиль изменился")
    root = stack.root / stack.app.access
    allowed = {name + ".json" for name in MOUNTS}
    if stack.app.authority:
        allowed.add("authority.pem")
    if {p.name for p in root.iterdir()} != allowed or any(
        p.stat().st_size > 1048576 for p in root.iterdir()
    ):
        raise ValueError("Проверьте состав закрытых настроек")
    try:
        packet = Packet(
            format=1,
            app=stack.app.model_copy(
                update={"access": "access", "previous_access": None, "restored": True}
            ),
            files={
                name: json.loads((root / (name + ".json")).read_bytes(), object_pairs_hook=unique)
                for name in MOUNTS
            },
            authority=certificate_bundle(root / "authority.pem") if stack.app.authority else "",
        )
        packet.checked()
        return packet
    except (ProgrammingError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError("Параметры активного профиля не согласованы") from None


def seal(stack: Stack, path: Path, recipient: Path) -> dict:
    secure_directory(path.parent)
    if path.suffix != ".age" or path.exists() or path.is_symlink():
        raise ValueError("Укажите новый файл .age в закрытом каталоге")
    if recipient.is_symlink() or not recipient.is_file() or recipient.stat().st_size > 4096:
        raise ValueError("Ожидается открытый ключ получателя")
    public = recipient.read_bytes().strip()
    if not re.fullmatch(rb"age1(?:pq1)?[a-z0-9]+", public):
        raise ValueError("Нужен один открытый ключ age из команды age-keygen -y")
    plain = snapshot(stack).model_dump_json().encode()
    encrypted = transform(plain, "--encrypt", "-r", public.decode("ascii"))
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(encrypted)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)
    return {"org": stack.app.org, "sha256": sha256(encrypted).hexdigest(), "bytes": len(encrypted)}


def unseal(
    home: Path,
    org: str,
    path: Path,
    identity: Path,
    digest: str,
    *,
    customer: Customer | None = None,
    ca_file: Path | None = None,
    port: int | None = None,
    subnet: str | None = None,
    check: bool = False,
) -> Installation:
    if (
        path.suffix != ".age"
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > LIMIT
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o077
    ):
        raise ValueError("Нужен закрытый архив .age размером до 8 МиБ")
    encrypted = path.read_bytes()
    if sha256(encrypted).hexdigest() != digest:
        raise ValueError("Контрольная сумма архива профиля не совпадает")
    private_bytes(identity)
    decoded = transform(encrypted, "--decrypt", "-i", str(identity.absolute()))
    try:
        packet = Packet.model_validate(json.loads(decoded, object_pairs_hook=unique))
        previous = packet.checked(reuse_authority=customer is None and ca_file is None)
    except (ProgrammingError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError("Содержимое архива не прошло проверку") from None
    target = customer or previous
    if (org, target.origin, target.admin) != (packet.app.org, previous.origin, previous.admin):
        raise ValueError("Не совпадают организация, адрес сайта или первый администратор")
    bundle = certificate_bundle(ca_file) if ca_file else ("" if customer else packet.authority)
    try:
        app, files = packet.materialize(
            target,
            bundle,
            packet.app.port if port is None else port,
            subnet if subnet is not None else packet.app.subnet,
        )
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError("Проверьте новые параметры установки") from None
    return app if check else persist(home, app, files)
