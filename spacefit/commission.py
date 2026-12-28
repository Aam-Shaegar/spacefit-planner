import argparse
import json
import os
from contextlib import closing
from secrets import token_bytes

from cryptography.fernet import Fernet
from pydantic import TypeAdapter

from spacefit.adapters.mail import SmtpMail
from spacefit.bootstrap import mail_service, object_store
from spacefit.config import Settings
from spacefit.domain.model import Identifier, Name
from spacefit.domain.search import Scope
from spacefit.model_check import check_models, usage
from spacefit.repository.company import required_channels
from spacefit.repository.db import Database, migrate, uid
from spacefit.repository.staff import provision
from spacefit.runtime import read_secrets


def ensure(db: Database, org: str, instance: str, name: str) -> dict:
    with db.transaction() as conn:
        if not conn.execute(
            "SELECT org FROM spacefit_installation WHERE org=%s AND instance=%s", (org, instance)
        ).fetchone():
            raise ValueError("Профиль не соответствует базе")
        rows = conn.execute("SELECT id,enabled FROM organizations").fetchall()
        if rows and rows != [{"id": org, "enabled": True}]:
            raise ValueError("В установке должна быть одна действующая организация")
    if not rows:
        provision(db, org, name)
    with db.transaction() as conn:
        status = conn.execute(
            """SELECT
         EXISTS(SELECT 1 FROM org_roles WHERE org=%s AND role='admin') AS activated,
         EXISTS(SELECT 1 FROM staff_invites WHERE org=%s AND issuer IS NULL AND expires_at>now()) AS pending,
         (SELECT count(*) FROM units WHERE org=%s) AS units""",
            (org, org, org),
        ).fetchone()
        if not status:
            raise ValueError("Не удалось прочитать организацию")
        return {**status, "requires": required_channels(conn, org)}


def probe(settings: Settings, component: str, instance: str) -> dict:
    status: dict[str, object] = {}
    with closing(Database(settings.dsn)) as db, db.transaction() as conn:
        if not conn.execute(
            """SELECT o.id FROM organizations o JOIN spacefit_installation i ON i.org=o.id
        WHERE o.id=%s AND o.enabled AND i.instance=%s""",
            (settings.tenant, instance),
        ).fetchone():
            raise ValueError("Проверьте назначение базы")
        status["database"] = True
        if component == "api":
            vault = Fernet(os.environ["SPACEFIT_ENROLLMENT_KEY"])
            for row in conn.execute(
                "SELECT actor,factor_cipher FROM org_roles WHERE org=%s AND factor_cipher IS NOT NULL",
                (settings.tenant,),
            ):
                if not vault.decrypt(row["factor_cipher"]).startswith(
                    f"{settings.tenant}/{row['actor']}/".encode()
                ):
                    raise ValueError("Неверная привязка ключа")
            status["enrollment"] = True
        elif component == "worker":
            heartbeat = conn.execute("""SELECT DISTINCT unnest(kinds) AS kind FROM worker_heartbeat
              WHERE observed_at>now()-interval '45 seconds'""").fetchall()
            active = {row["kind"] for row in heartbeat}
            required = {"search", "purge", "import", "export", "resync", "crm"}
            if os.getenv("SPACEFIT_ML_URL"):
                required.add("extract")
            if not required <= active:
                raise ValueError("Фоновые обработчики ещё не готовы")
            status["jobs"] = True
    if component == "api":
        mail = mail_service(settings)
        if isinstance(mail, SmtpMail):
            with mail.connection() as client:
                if client.noop()[0] != 250:
                    raise ValueError("Проверьте ответ SMTP")
            status["smtp"] = True
        else:
            status["preview"] = True
    store = object_store(settings)
    if not store:
        raise ValueError("Подключите хранилище")
    store.ready()
    scope = Scope(org=settings.tenant, project="health", actor="probe")
    name = uid()
    content = token_bytes(32)
    store.put(scope, name, content, "application/octet-stream")
    try:
        if store.read(scope, name) != content:
            raise ValueError("Не удалось вернуть контрольный объект")
    finally:
        store.delete(scope, name)
    status["storage"] = True
    if component == "models" or (component == "worker" and os.getenv("SPACEFIT_ML_URL")):
        status["models"] = check_models(settings, store, scope)
    return status


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("component", choices=["migrate", "manage", "api", "worker", "models"])
    parser.add_argument("--instance", required=True)
    parser.add_argument("--name")
    parser.add_argument("--existing", action="store_true")
    args = parser.parse_args()
    read_secrets("worker" if args.component == "models" else args.component)
    settings = Settings.load()
    instance = TypeAdapter(Identifier).validate_python(args.instance)
    org = TypeAdapter(Identifier).validate_python(settings.tenant)
    report: dict
    if args.component == "migrate":
        report = {
            "migrations": migrate(
                settings.dsn, installation=(org, instance), existing=args.existing
            )
        }
    elif args.component == "manage":
        with closing(Database(settings.dsn)) as db:
            report = ensure(db, org, instance, TypeAdapter(Name).validate_python(args.name))
            report["modelUse"] = usage(db, org)
    else:
        report = probe(settings, args.component, instance)
    print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(
            "Проверка контура не пройдена. Тип ошибки " + type(error).__name__
        ) from None
