import json
import os
import sys
import time
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import EmailStr, TypeAdapter

from spacefit.config import Settings
from spacefit.service.errors import Missing, Unavailable


class PreviewMail:
    host = "local-inbox"

    def __init__(self, settings: Settings, directory: Path = Path("/tmp/spacefit-mail")):
        if (
            settings.environment != "development"
            or not settings.origin.startswith("http://127.0.0.1:")
            or os.getenv("SPACEFIT_SMTP_HOST")
        ):
            raise ValueError("Локальная почта разрешена только на отдельном стенде")
        self.directory = directory
        directory.mkdir(mode=0o700, exist_ok=True)

    def path(self, email: str) -> Path:
        return self.directory / sha256(email.casefold().encode()).hexdigest()

    def send(self, email: str, subject: str, body: str) -> None:
        now = time.time()
        files = sorted(self.directory.iterdir(), key=lambda item: item.name)
        for file in files:
            try:
                if len(file.name) == 64 and file.stat().st_mtime < now - 900:
                    file.unlink(missing_ok=True)
            except FileNotFoundError:
                continue
        if sum(1 for entry in self.directory.iterdir()) >= 100 and not self.path(email).exists():
            raise Unavailable("Временная почта заполнена")
        with NamedTemporaryFile(mode="w", dir=self.directory, delete=False) as handle:
            json.dump({"subject": subject, "body": body}, handle)
        os.replace(handle.name, self.path(email))

    def last(self, email: str) -> dict[str, str]:
        file = self.path(email)
        if not file.exists() or file.stat().st_mtime < time.time() - 900:
            raise Missing("Нет свежего письма для этого адреса")
        return json.loads(file.read_bytes())


def main() -> None:
    from spacefit.runtime import read_secrets

    if os.getenv("SPACEFIT_PREVIEW_MAIL") != "1":
        raise SystemExit("Локальная почта не подключена")
    read_secrets("api")
    address = TypeAdapter(EmailStr).validate_python(sys.stdin.readline().strip())
    try:
        print(json.dumps(PreviewMail(Settings.load()).last(address)))
    except Missing:
        print("{}")


if __name__ == "__main__":
    main()
