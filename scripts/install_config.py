import json
import os
import re
import tempfile
from datetime import UTC, datetime
from hashlib import sha256
from ipaddress import IPv4Network
from pathlib import Path
from secrets import token_hex, token_urlsafe
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from psycopg.conninfo import make_conninfo
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, TypeAdapter, model_validator

Mode = Literal["development", "staging", "production"]
CompanyId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")]
DbRole = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,62}$")]
Port = Annotated[int, Field(ge=1, le=65535, strict=True)]
Host = Annotated[str, Field(min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]*$")]
Label = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[^\x00-\x1f\x7f]+$")]
Bucket = Annotated[
    str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9.-]*[a-z0-9]$")
]
Region = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,48}$")]
Private = Annotated[SecretStr, Field(min_length=1, max_length=4096)]


def check_https(address: str) -> None:
    parsed = urlsplit(address)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.port == 0
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or address != "https://" + parsed.netloc
        or not re.fullmatch(r"[a-z0-9.-]+(:[0-9]+)?", parsed.netloc)
        or parsed.hostname in {"localhost", "127.0.0.1"}
    ):
        raise ValueError("Укажите отдельный HTTPS-адрес без пути и параметров")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Postgres(Strict):
    host: Host
    port: Port = 5432
    name: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,63}$")]
    owner: DbRole
    owner_password: Private
    runtime: DbRole
    runtime_password: Private
    reader: DbRole
    custodian: DbRole | None = None

    @model_validator(mode="after")
    def separate(self) -> Self:
        names = [
            self.owner,
            self.runtime,
            self.reader,
            *([self.custodian] if self.custodian else []),
        ]
        if len(set(names)) != len(names) or self.owner_password == self.runtime_password:
            raise ValueError("Разделите учётные записи базы данных")
        return self

    def connection(
        self, owner: bool, *, development: bool, authority: bool = False
    ) -> dict[str, str]:
        password = self.owner_password if owner else self.runtime_password
        root = "/run/secrets/authority" if authority else "system"
        options = {} if development else {"sslmode": "verify-full", "sslrootcert": root}
        return {
            "SPACEFIT_DATABASE_URL": make_conninfo(
                host=self.host,
                port=self.port,
                dbname=self.name,
                user=self.owner if owner else self.runtime,
                password=password.get_secret_value(),
                **options,
            )
        }


class Storage(Strict):
    endpoint: str
    bucket: Bucket
    region: Region = "us-east-1"
    access: Private
    secret: Private
    worker_access: Private
    worker_secret: Private

    def credentials(self, worker: bool) -> dict[str, str]:
        access, secret = (
            (self.worker_access, self.worker_secret) if worker else (self.access, self.secret)
        )
        return {
            "SPACEFIT_S3_ACCESS": access.get_secret_value(),
            "SPACEFIT_S3_SECRET": secret.get_secret_value(),
        }


class Smtp(Strict):
    host: Host
    port: Port = 587
    sender: EmailStr
    username: Annotated[str, Field(min_length=1, max_length=254, pattern=r"^[^\x00-\x1f\x7f]+$")]
    password: Private


class Customer(Strict):
    admin: EmailStr
    origin: str
    database: Postgres
    storage: Storage
    email: Smtp
    trusted_proxies: tuple[str, ...] = ()
    workers: int = Field(default=4, ge=1, le=64, strict=True)

    @model_validator(mode="after")
    def confirm(self) -> Self:
        check_https(self.origin)
        check_https(self.storage.endpoint)
        if (
            self.storage.access == self.storage.worker_access
            or self.storage.secret == self.storage.worker_secret
        ):
            raise ValueError("Выделите разные ключи S3 для приложения и обработчика")
        return self


AccessDirectory = Annotated[str, Field(pattern=r"^access(-[a-f0-9]{20})?$")]


class Installation(Strict):
    restored: bool = Field(default=False, strict=True)
    access: AccessDirectory = "access"
    previous_access: AccessDirectory | None = None
    format: Literal[1] = 1
    authority: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    subnet: str | None = None
    org: CompanyId
    project: Annotated[str, Field(pattern=r"^spacefit_[0-9a-f]{16}$")]
    mode: Mode
    name: Label
    port: int = Field(ge=1024, le=65535, strict=True)
    origin: str
    admin: EmailStr
    runtime: DbRole
    reader: DbRole
    custodian: DbRole | None = None
    bucket_url: str
    bucket: Bucket
    region: Region
    smtp_host: Host | None = None
    smtp_port: Port = 587
    smtp_user: str = ""
    smtp_from: EmailStr | None = None
    trusted_proxies: tuple[str, ...] = ()
    workers: int = Field(default=4, ge=1, le=64, strict=True)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        from ipaddress import ip_address

        if self.access == self.previous_access or (
            self.mode == "development"
            and (self.access != "access" or self.previous_access is not None or self.restored)
        ):
            raise ValueError("Проверьте версию подключений")
        if self.subnet:
            network = IPv4Network(self.subnet)
            if not (
                24 <= network.prefixlen <= 28
                and any(
                    network.subnet_of(IPv4Network(range_))
                    for range_ in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
                )
            ):
                raise ValueError("Для контейнеров нужен частный диапазон IPv4 от /24 до /28")
        for address in self.trusted_proxies:
            value = ip_address(address)
            if value.is_multicast or value.is_unspecified or "%" in address:
                raise ValueError("Укажите адрес прокси")
        if self.mode == "development":
            if (
                self.origin != f"http://127.0.0.1:{self.port}"
                or self.authority
                or self.smtp_host
                or self.smtp_user
                or self.smtp_from
                or self.trusted_proxies
                or self.bucket_url != "http://storage:9000"
                or self.bucket != "spacefit-dev"
            ):
                raise ValueError("Проверьте изоляцию локального стенда")
        else:
            check_https(self.origin)
            check_https(self.bucket_url)
            if not self.smtp_host or not self.smtp_from or not self.smtp_user:
                raise ValueError("Подключите почту")
        return self


def secure_directory(directory: Path) -> None:
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or directory.stat().st_uid != os.getuid()
        or directory.stat().st_mode & 0o077
    ):
        raise ValueError("Требуется закрытый каталог владельца с режимом 0700")


def private_bytes(path: Path) -> bytes:
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o077
        or path.stat().st_size > 1048576
    ):
        raise ValueError("Нужен собственный закрытый файл размером до 1 МиБ")
    return path.read_bytes()


def write_private(path: Path, value: dict | str, *, mount: bool = False) -> None:
    if path.exists() or path.is_symlink():
        raise ValueError("Файл уже существует")
    data = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if mount:
        path.chmod(0o444)


def certificate_bundle(path: Path) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1048576:
        raise ValueError("Укажите файл открытых сертификатов в формате PEM до 1 МиБ")
    return public_bundle(path.read_bytes())


def public_bundle(source: bytes) -> str:
    try:
        certificates = x509.load_pem_x509_certificates(source)
        now = datetime.now(UTC)
        if not certificates or len(certificates) > 256:
            raise ValueError
        for cert in certificates:
            if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
                raise ValueError
            if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
                raise ValueError
        normal = b"".join(cert.public_bytes(serialization.Encoding.PEM) for cert in certificates)
        if normal.split() != source.split():
            raise ValueError
        return normal.decode("ascii")
    except (ValueError, x509.ExtensionNotFound, x509.DuplicateExtension):
        raise ValueError(
            "Нужны только действующие открытые сертификаты удостоверяющих центров в PEM"
        ) from None


def read_customer(path: Path) -> Customer:
    try:
        return Customer.model_validate_json(private_bytes(path))
    except ValueError:
        raise ValueError("Проверьте закрытый файл подключений, режим 0600 и поля шаблона") from None


def read_profile(home: Path, org: str) -> Installation:
    directory = home / TypeAdapter(CompanyId).validate_python(org)
    secure_directory(home)
    secure_directory(directory)
    profile = Installation.model_validate_json(private_bytes(directory / "profile.json"))
    if org != profile.org:
        raise ValueError("Несовпадение организации")
    check_access(directory, profile)
    return profile


def check_access(directory: Path, profile: Installation) -> None:
    bundle = directory / profile.access
    secure_directory(bundle)
    for item in bundle.iterdir():
        if (
            item.is_symlink()
            or not item.is_file()
            or item.stat().st_uid != os.getuid()
            or item.stat().st_mode & 0o222
        ):
            raise ValueError("Проверьте права на подключаемые секреты")
    certificate = bundle / "authority.pem"
    if profile.authority:
        if (
            not certificate.is_file()
            or sha256(certificate.read_bytes()).hexdigest() != profile.authority
        ):
            raise ValueError("Проверьте контрольную сумму сертификатов подключения")
    elif certificate.exists():
        raise ValueError("В профиле не заявлены сертификаты подключения")


def inputs(customer: Customer | None) -> tuple[Postgres, Storage]:
    if customer:
        return customer.database, customer.storage
    db = Postgres(
        host="db",
        name="planner",
        owner="owner",
        owner_password=SecretStr(token_urlsafe(34)),
        runtime="sf_runtime",
        runtime_password=SecretStr(token_urlsafe(34)),
        reader="sf_reader",
    )
    access, secret = SecretStr(token_urlsafe(26)), SecretStr(token_urlsafe(34))
    return db, Storage(
        endpoint="http://storage:9000",
        bucket="spacefit-dev",
        access=access,
        secret=secret,
        worker_access=access,
        worker_secret=secret,
    )


def layout(
    org: str,
    name: str,
    port: int,
    *,
    mode: Mode = "development",
    customer: Customer | None = None,
    subnet: str | None = None,
    bundle: str = "",
) -> tuple[Installation, dict[str, dict | str]]:
    if (mode == "development") != (customer is None):
        raise ValueError("Для рабочей установки и стенда нужны отдельные параметры")
    if bundle and not customer:
        raise ValueError("Сертификаты подключений нужны только для внешних служб")
    db, store = inputs(customer)
    profile = Installation(
        org=org,
        mode=mode,
        name=name.strip(),
        port=port,
        project="spacefit_" + token_hex(8),
        origin=customer.origin if customer else f"http://127.0.0.1:{port}",
        admin=customer.admin if customer else "owner@example.org",
        runtime=db.runtime,
        reader=db.reader,
        custodian=db.custodian,
        bucket=store.bucket,
        bucket_url=store.endpoint,
        region=store.region,
        smtp_host=customer.email.host if customer else None,
        smtp_port=customer.email.port if customer else 587,
        smtp_user=customer.email.username if customer else "",
        smtp_from=customer.email.sender if customer else None,
        trusted_proxies=customer.trusted_proxies if customer else (),
        workers=customer.workers if customer else 2,
        subnet=subnet,
        authority=sha256(bundle.encode("ascii")).hexdigest() if bundle else None,
    )
    owner = db.connection(True, development=not customer, authority=bool(bundle))
    app = db.connection(False, development=not customer, authority=bool(bundle))
    shared = {"SPACEFIT_CONTACT_KEY": token_urlsafe(40)}
    api = {
        **app,
        **store.credentials(False),
        **shared,
        "SPACEFIT_ENROLLMENT_KEY": Fernet.generate_key().decode(),
    }
    grants = dict(owner)
    files: dict[str, dict | str] = {
        "api.json": api,
        "worker.json": {**app, **store.credentials(True), **shared},
        "management.json": app,
        "owner.json": owner,
        "grants.json": grants,
    }
    if bundle:
        files["authority.pem"] = bundle
    if customer:
        api["SPACEFIT_SMTP_PASSWORD"] = customer.email.password.get_secret_value()
    else:
        grants.update(
            SPACEFIT_RUNTIME_PASSWORD=db.runtime_password.get_secret_value(),
            SPACEFIT_READER_PASSWORD=token_urlsafe(34),
        )
        files["postgres"] = db.owner_password.get_secret_value()
        files["storage"] = (
            '"' + store.access.get_secret_value() + "," + store.secret.get_secret_value() + '"'
        )
    return profile, files


def persist(home: Path, profile: Installation, files: dict[str, dict | str]) -> Installation:
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    secure_directory(home)
    destination = home / profile.org
    if destination.exists() or destination.is_symlink():
        raise ValueError("Профиль уже создан. Для запуска используйте up.")
    for candidate in home.glob("*/profile.json"):
        if candidate.parent.name.startswith("."):
            continue
        known = read_profile(home, candidate.parent.name)
        if (
            known.subnet
            and profile.subnet
            and IPv4Network(known.subnet).overlaps(IPv4Network(profile.subnet))
        ):
            raise ValueError("Подсеть уже занята")
        if known.port == profile.port or known.origin == profile.origin:
            raise ValueError("Порт или адрес уже выделен другой организации")
        if (
            known.mode != "development"
            and profile.mode != "development"
            and urlsplit(known.origin).hostname == urlsplit(profile.origin).hostname
        ):
            raise ValueError("Для отдельной компании или среды укажите другое имя хоста")
        if known.project == profile.project:
            raise ValueError("Этот экземпляр уже зарегистрирован")
        if profile.mode != "development" and (known.bucket_url, known.bucket) == (
            profile.bucket_url,
            profile.bucket,
        ):
            raise ValueError("Выделите отдельный бакет")
    with tempfile.TemporaryDirectory(dir=home, prefix=".new-") as stage:
        root = Path(stage)
        access = root / profile.access
        access.mkdir(mode=0o700)
        for file, data in files.items():
            write_private(access / file, data, mount=True)
        write_private(root / "profile.json", profile.model_dump(mode="json"))
        check_access(root, profile)
        root.rename(destination)
    return profile


def create(
    home: Path,
    org: str,
    name: str,
    port: int,
    *,
    mode: Mode = "development",
    customer: Customer | None = None,
    subnet: str | None = None,
    ca_file: Path | None = None,
) -> Installation:
    bundle = certificate_bundle(ca_file) if ca_file is not None else ""
    profile, files = layout(
        org, name, port, mode=mode, customer=customer, subnet=subnet, bundle=bundle
    )
    return persist(home, profile, files)


def questionnaire() -> Customer:
    import sys
    from getpass import getpass

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Для пошагового подключения нужен закрытый терминал")

    def field(name: str, default: str | None = None, private: bool = False) -> str:
        prompt = name + (" [" + default + "]" if default else "") + " · "
        while True:
            answer = getpass(prompt) if private else input(prompt).strip()
            if answer:
                return answer
            if default is not None:
                return default
            print("Введите значение")

    def port(name: str, default: int) -> int:
        while True:
            number = field(name, str(default))
            if (
                number.isascii()
                and number.isdigit()
                and len(number) <= 5
                and 1 <= int(number) <= 65535
            ):
                return int(number)
            print("Номер порта от 1 до 65535")

    print("Сайт и доступ к кабинету")
    origin = field("Адрес сайта с https без пути и завершающего слеша")
    admin = field("Рабочая почта первого администратора")
    proxies = field("IP доверенных прокси через запятую, Enter для пропуска", "")
    print("Отдельная база PostgreSQL и заранее созданные роли")
    db = dict(
        host=field("Адрес сервера PostgreSQL"),
        port=port("Порт PostgreSQL", 5432),
        name=field("База данных"),
        owner=field("Владелец схемы"),
        owner_password=field("Пароль владельца", private=True),
        runtime=field("Роль приложения"),
        runtime_password=field("Пароль приложения", private=True),
        reader=field("Роль сверки"),
        custodian=field("Роль передачи, Enter для пропуска", "") or None,
    )
    print("Закрытое хранилище S3")
    storage = dict(
        endpoint=field("Адрес S3 с https"),
        bucket=field("Бакет"),
        region=field("Регион", "us-east-1"),
        access=field("Идентификатор доступа API", private=True),
        secret=field("Секрет API", private=True),
        worker_access=field("Идентификатор доступа обработчика", private=True),
        worker_secret=field("Секрет обработчика", private=True),
    )
    print("Отправка писем через SMTP с STARTTLS")
    email = dict(
        host=field("Адрес SMTP"),
        port=port("Порт SMTP", 587),
        sender=field("Адрес отправителя"),
        username=field("Имя пользователя"),
        password=field("Пароль SMTP", private=True),
    )
    return Customer.model_validate(
        dict(
            origin=origin,
            admin=admin,
            database=db,
            storage=storage,
            email=email,
            trusted_proxies=tuple(item.strip() for item in proxies.split(",") if item.strip()),
        )
    )
