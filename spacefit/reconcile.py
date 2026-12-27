import argparse
import os
import sys
from pathlib import Path

from spacefit.domain.reconciliation import Register
from spacefit.repository.reconciliation import registers
from spacefit.service.reconciliation import compare


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("register", type=Path)
    args = parser.parse_args()
    if args.register.stat().st_size > 64 * 1024**2:
        parser.error("Выгрузка больше 64 МиБ")
    external = Register.model_validate_json(args.register.read_bytes())
    if external.org != args.org:
        parser.error("Указана другая организация")
    local, issues = registers(os.environ["SPACEFIT_RECONCILE_DSN"], args.org)
    result = compare(local, external, issues)
    print(result.model_dump_json(by_alias=True))
    return 2 if result.differences else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(
            f"Сверка остановлена ({type(error).__name__}). Проверьте выгрузку и доступ к данным.",
            file=sys.stderr,
        )
        sys.exit(1)
