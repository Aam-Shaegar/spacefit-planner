import json
import os
from pathlib import Path

DATABASE = {"SPACEFIT_DATABASE_URL"}
FILES = {"SPACEFIT_S3_ACCESS", "SPACEFIT_S3_SECRET"}
INFERENCE = {"SPACEFIT_ML_KEY"}
PROFILES = {"SPACEFIT_CRM_PROFILES", "SPACEFIT_CONTACT_KEY"}
ACCESS = {
    "api": DATABASE
    | FILES
    | PROFILES
    | {
        "SPACEFIT_TOTP_KEYS",
        "SPACEFIT_ENROLLMENT_KEY",
        "SPACEFIT_SMTP_PASSWORD",
        "SPACEFIT_PAYMENT_PROFILES",
        "SPACEFIT_STOCK_FEEDS",
    },
    "worker": DATABASE | FILES | INFERENCE | PROFILES | {"SPACEFIT_MODEL_ROUTES"},
    "ml": INFERENCE,
    "migrate": DATABASE,
    "seed": DATABASE,
    "manage": DATABASE,
    "custody": DATABASE,
    "roles": DATABASE | {"SPACEFIT_RUNTIME_PASSWORD", "SPACEFIT_READER_PASSWORD"},
}


def read_secrets(component: str) -> None:
    address = os.getenv("SPACEFIT_CONFIG_FILE")
    if not address:
        return
    try:
        path = Path(address)
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            raise ValueError
        raw = json.loads(path.read_bytes())
        if not isinstance(raw, dict) or not set(raw) <= ACCESS[component]:
            raise ValueError
        if any(
            not isinstance(value, str) or not value or "\0" in value or name in os.environ
            for name, value in raw.items()
        ):
            raise ValueError
    except (OSError, ValueError, KeyError):
        raise ValueError("Проверьте файл настроек и права выбранного процесса") from None
    os.environ.update(raw)
