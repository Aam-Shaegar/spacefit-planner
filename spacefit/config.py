import os
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import urlparse

from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict


@dataclass(frozen=True)
class Settings:
    dsn: str
    origin: str
    tenant: str
    environment: str = "development"
    workers: int = 4
    trusted_proxies: tuple[str, ...] = ()

    @classmethod
    def load(cls) -> "Settings":
        env = os.environ
        origin = env["SPACEFIT_ORIGIN"].rstrip("/")
        environment = env.get("SPACEFIT_ENV", "production")
        parsed = urlparse(origin)
        if environment not in {"development", "staging", "production"}:
            raise ValueError("Недопустимый контур")
        if parsed.scheme != "https" and not (
            environment == "development"
            and parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1"}
        ):
            raise ValueError("Требуется HTTPS")
        if (
            not parsed.hostname
            or parsed.path
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port == 0
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Укажите только адрес сайта")
        dsn = env["SPACEFIT_DATABASE_URL"]
        try:
            db = conninfo_to_dict(dsn)
        except ProgrammingError:
            raise ValueError("Проверьте параметры PostgreSQL") from None
        if environment != "development":
            host = str(db.get("host", ""))
            if not host or (
                (not host.startswith("/") or "," in host) and db.get("sslmode") != "verify-full"
            ):
                raise ValueError("Для сетевого доступа к PostgreSQL требуется проверка сертификата")
        workers = int(env.get("SPACEFIT_WORKERS", "4"))
        if not 1 <= workers <= 64:
            raise ValueError("Поддерживается от одного до 64 обработчиков")
        proxies = env.get("SPACEFIT_TRUSTED_PROXIES", "").strip()
        try:
            addresses = [ip_address(item.strip()) for item in proxies.split(",")] if proxies else []
            if any(
                addr.is_unspecified or addr.is_multicast or "%" in str(addr) for addr in addresses
            ):
                raise ValueError
        except ValueError:
            raise ValueError("Укажите отдельные IP-адреса доверенных прокси") from None
        return cls(
            dsn=dsn,
            origin=origin,
            tenant=env["SPACEFIT_ORG"],
            environment=environment,
            workers=workers,
            trusted_proxies=tuple(str(addr) for addr in addresses),
        )
