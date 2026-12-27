import argparse
import os
import sys
from pathlib import Path

from spacefit.adapters.archive import ProtectedArchive
from spacefit.adapters.s3 import S3Store
from spacefit.repository.recovery import PgRecovery
from spacefit.service.recovery import transfer


def main() -> None:
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("backup", "verify", "restore"))
    parser.add_argument("archive", type=Path)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--key", required=True, type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--development-shares", action="store_true")
    args = parser.parse_args()
    development = os.getenv("SPACEFIT_ENV") == "development"
    if (args.action == "backup") != (args.sha256 is None):
        parser.error("Только verify и restore требуют --sha256")
    if args.development_shares and (not development or args.action != "restore"):
        parser.error("Сохранение тестовых ссылок разрешено только для восстановления разработки")
    db = store = None
    if args.action != "verify":
        prefix = "SPACEFIT_RESTORE_" if args.action == "restore" else "SPACEFIT_"
        db = PgRecovery(os.environ[prefix + "DATABASE_URL"], development)
        prefix += "S3_"
        endpoint = os.environ[prefix + "ENDPOINT"]
        if not (endpoint.startswith("https://") or development):
            parser.error("Внешнее хранилище требует HTTPS")
        store = S3Store(
            endpoint,
            os.environ[prefix + "BUCKET"],
            os.environ[prefix + "ACCESS"],
            os.environ[prefix + "SECRET"],
            os.environ.get(prefix + "REGION", "us-east-1"),
        )
    outcome = transfer(
        args.scratch,
        ProtectedArchive(),
        args.archive,
        args.key,
        expected=args.sha256,
        db=db,
        files=store,
        keep_shares=args.development_shares,
    )
    print(outcome.model_dump_json(by_alias=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            f"Копирование остановлено ({type(error).__name__}). Проверьте конфигурацию, права, свободное место и квитанцию.",
            file=sys.stderr,
        )
        sys.exit(1)
