import argparse
import sys

from pydantic import EmailStr, TypeAdapter

from spacefit.config import Settings
from spacefit.domain.model import Identifier, Name
from spacefit.domain.team import FirstInvite
from spacefit.repository.db import Database
from spacefit.repository.staff import grant, provision
from spacefit.repository.team import PgTeam
from spacefit.runtime import read_secrets
from spacefit.service.errors import Conflict, Missing


def main() -> None:
    cli = argparse.ArgumentParser()
    commands = cli.add_subparsers(dest="action", required=True)
    tenant = commands.add_parser("tenant")
    tenant.add_argument("--org", required=True)
    tenant.add_argument("--name", required=True)
    admin = commands.add_parser("first-admin")
    admin.add_argument("--org", required=True)
    admin.add_argument("--email", required=True)
    invite = commands.add_parser("first-invite")
    invite.add_argument("--org", required=True)
    recovery = commands.add_parser("recover-admin")
    recovery.add_argument("--org", required=True)
    args = cli.parse_args()
    org = TypeAdapter(Identifier).validate_python(args.org)
    read_secrets("manage")
    db = Database(Settings.load().dsn)
    try:
        if args.action == "tenant":
            provision(db, org, TypeAdapter(Name).validate_python(args.name))
            print("Организация создана")
        elif args.action in {"first-invite", "recover-admin"}:
            try:
                first = FirstInvite.model_validate_json(sys.stdin.buffer.read(4096))
                PgTeam(db).first(
                    org, first.email, first.code, recover=args.action == "recover-admin"
                )
            except ValueError:
                cli.error("Передайте адрес и новый код приглашения через стандартный ввод")
            except (Conflict, Missing):
                cli.error("Проверьте организацию, адрес и число действующих администраторов")
            print("Первое приглашение доступно в течение 24 часов")
        else:
            email = TypeAdapter(EmailStr).validate_python(args.email)
            with db.transaction() as conn:
                conn.execute("SELECT id FROM organizations WHERE id=%s FOR UPDATE", (org,))
                if conn.execute(
                    "SELECT actor FROM org_roles WHERE org=%s AND role='admin'", (org,)
                ).fetchone():
                    cli.error("Первый администратор уже назначен")
                actor = grant(conn, org, email, "admin")
            print(f"Ключ второго фактора привяжите к {org}/{actor}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
