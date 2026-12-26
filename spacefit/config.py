import os
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class Settings:
    dsn: str
    origin: str
    tenant: str
    environment: str = "development"
    workers: int = 4

    @classmethod
    def load(cls) -> "Settings":
        env = os.environ
        origin = env["SPACEFIT_ORIGIN"].rstrip("/")
        environment = env.get("SPACEFIT_ENV", "production")
        parsed = urlparse(origin)
        if environment not in {"development", "staging", "production"}:
            raise ValueError("Недопустимый контур")
        if parsed.scheme != "https" and not (
            environment == "development" and parsed.hostname in {"localhost", "127.0.0.1"}
        ):
            raise ValueError("Требуется HTTPS")
        if not parsed.hostname or parsed.path or parsed.username or parsed.query or parsed.fragment:
            raise ValueError("Укажите только адрес сайта")
        return cls(
            dsn=env["SPACEFIT_DATABASE_URL"],
            origin=origin,
            tenant=env["SPACEFIT_ORG"],
            environment=environment,
            workers=int(env.get("SPACEFIT_WORKERS", "4")),
        )
