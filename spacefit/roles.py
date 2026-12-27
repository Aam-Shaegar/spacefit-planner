import argparse
import os
import re

import psycopg
from psycopg import sql

from spacefit.config import Settings
from spacefit.runtime import read_secrets

COLUMNS = {
    "organizations": "id",
    "leads": "org,id,channel,revision,stage,crm_id,erased_at",
    "lead_events": "org,lead_id,revision,event_id",
    "events": "org,id,delivered_at",
    "orders": "org,id,channel,provider_id,amount,currency,status,quantity,actor",
    "ledger": "org,account,operation,kind,units",
    "payment_receipts": "org,channel,order_id,status",
}


def restricted(conn: psycopg.Connection, name: str, password: str | None) -> sql.Identifier:
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,62}", name) or name in {
        "public",
        "postgres",
        conn.info.user,
    }:
        raise ValueError("Укажите отдельную роль приложения")
    role = sql.Identifier(name)
    found = conn.execute(
        """SELECT NOT rolcanlogin OR rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls
        OR has_database_privilege(r.oid,current_database(),'CREATE')
        OR EXISTS(SELECT 1 FROM pg_auth_members m WHERE m.member=r.oid)
        OR EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
        WHERE c.relowner=r.oid AND n.nspname='public')
        FROM pg_roles r WHERE rolname=%s""",
        (name,),
    ).fetchone()
    if found:
        if found[0]:
            raise ValueError("Нужна роль входа без административных привилегий и членства")
    elif password and len(password) >= 32:
        encoded = conn.pgconn.encrypt_password(password.encode(), name.encode(), b"scram-sha-256")
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(encoded.decode()))
        )
    else:
        raise ValueError("Роль должна быть подготовлена владельцем БД")
    schema = conn.execute(
        "SELECT current_schema(),has_schema_privilege(%s,'public','CREATE')", (name,)
    ).fetchone()
    if not schema or schema[0] != "public" or schema[1]:
        raise ValueError("Выделите схему public без права создания для рабочих ролей")
    conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    return role


def configure(dsn: str, runtime: str, reader: str, *, local: bool = False) -> None:
    if runtime == reader:
        raise ValueError("Работе и сверке нужны отдельные роли")
    with psycopg.connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('spacefit.migrations'))")
        server = restricted(
            conn, runtime, os.getenv("SPACEFIT_RUNTIME_PASSWORD") if local else None
        )
        observer = restricted(
            conn, reader, os.getenv("SPACEFIT_READER_PASSWORD") if local else None
        )
        for role in (server, observer):
            for objects in ("TABLES", "SEQUENCES"):
                conn.execute(
                    sql.SQL("REVOKE ALL ON ALL {} IN SCHEMA public FROM {}").format(
                        sql.SQL(objects), role
                    )
                )
        conn.execute(
            sql.SQL(
                "GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO {}"
            ).format(server)
        )
        conn.execute(sql.SQL("GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {}").format(server))
        conn.execute(
            sql.SQL("REVOKE INSERT,UPDATE,DELETE ON schema_changes FROM {}").format(server)
        )
        conn.execute(
            sql.SQL(
                "REVOKE UPDATE,DELETE ON audit,ledger,payment_receipts,model_changes FROM {}"
            ).format(server)
        )
        for table, columns in COLUMNS.items():
            statement = sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                sql.SQL(",").join(sql.Identifier(name) for name in columns.split(",")),
                sql.Identifier(table),
                observer,
            )
            conn.execute(statement)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--reader", required=True)
    args = parser.parse_args()
    read_secrets("roles")
    settings = Settings.load()
    configure(settings.dsn, args.runtime, args.reader, local=settings.environment == "development")


if __name__ == "__main__":
    main()
