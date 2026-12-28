import os
import re
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from spacefit.domain.recovery import Inventory
from spacefit.repository.db import Connection

OBJECTS = """
SELECT org,project,'assets/'||id AS key,mime,sha256,bytes AS size FROM assets
UNION ALL SELECT org,project,'layers/'||id||'/'||layer_hash||'.json','application/json',layer_hash,NULL
FROM recognitions WHERE layer_hash IS NOT NULL
UNION ALL SELECT org,project,'exports/'||id||'.pdf','application/pdf',NULL,(output->>'bytes')::bigint
FROM jobs WHERE kind='export' AND state='complete'
UNION ALL SELECT org,'catalog','imports/'||id,'application/zip',payload->>'sha256',NULL
FROM catalog_batches WHERE kind='zip' AND result IS NULL
ORDER BY org,project,key
"""
TRACKED = (
    "organizations",
    "projects",
    "assets",
    "plan_revisions",
    "furniture",
    "searches",
    "layouts",
    "jobs",
    "events",
    "recognitions",
    "leads",
    "orders",
    "payment_receipts",
    "ledger",
    "statements",
)


def inventory(conn: Connection) -> Inventory:
    info = conn.execute("""SELECT transaction_timestamp() AS at,current_database() AS database,
            current_setting('server_version_num')::integer AS server,current_schema() AS namespace""").fetchone()
    if not info or info.pop("namespace") != "public":
        raise ValueError("Выделите отдельную БД с рабочей схемой public")
    changes = conn.execute("SELECT file,digest FROM schema_changes ORDER BY file").fetchall()
    counts = {}
    tracked: tuple[str, ...] = TRACKED
    if any(change["file"] == "013_company.sql" for change in changes):
        tracked = (*tracked, "company_history", "company_images")
    if any(change["file"] == "017_notices.sql" for change in changes):
        tracked = (*tracked, "visit_notices")
    if any(change["file"] == "019_inference.sql" for change in changes):
        tracked = (*tracked, "model_registry")
    if any(change["file"] == "020_launch.sql" for change in changes):
        tracked = (*tracked, "launch_reviews")
    for table in tracked:
        item = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(table))
        ).fetchone()
        assert item
        counts[table] = item["n"]
    return Inventory.model_validate(
        {
            **info,
            "changes": {row["file"]: row["digest"] for row in changes},
            "counts": counts,
            "files": conn.execute(OBJECTS).fetchall(),
        }
    )


class PgRecovery:
    def __init__(self, dsn: str, development: bool = False):
        self.dsn = dsn
        config = {k: str(v) for k, v in conninfo_to_dict(dsn).items() if v is not None}
        self.database = config.get("dbname", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,63}", self.database) or self.database in {
            "postgres",
            "template0",
            "template1",
        }:
            raise ValueError("Укажите отдельную именованную базу продукта")
        if not config.get("host") or not config.get("user"):
            raise ValueError("В DSN укажите пользователя и адрес")
        if (
            (not config["host"].startswith("/") or "," in config["host"])
            and config.get("sslmode") != "verify-full"
            and not (development and config["host"] in {"localhost", "127.0.0.1", "db"})
        ):
            raise ValueError("Для резервирования нужна проверка TLS")
        allowed = {
            "host",
            "port",
            "dbname",
            "user",
            "sslmode",
            "sslrootcert",
            "sslcert",
            "sslkey",
            "connect_timeout",
            "passfile",
            "password",
            "channel_binding",
        }
        if set(config) - allowed:
            raise ValueError("Оставьте в DSN только параметры подключения")
        self.env = {"PATH": os.environ["PATH"], "PGCONNECT_TIMEOUT": "5"}
        for name, value in config.items():
            field = {
                "dbname": "PGDATABASE",
                "connect_timeout": "PGCONNECT_TIMEOUT",
                "channel_binding": "PGCHANNELBINDING",
            }.get(name, "PG" + name.upper())
            self.env[field] = value

    def execute(self, *args: str) -> None:
        result = subprocess.run(
            args,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=5400,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(
                f"Сбой {args[0]}, код {result.returncode}. Проверьте версии, роль и место"
            )

    def snapshot(self, path: Path) -> Inventory:
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            row = conn.execute("SELECT pg_export_snapshot() AS ticket").fetchone()
            assert row
            state = inventory(conn)
            self.execute(
                "pg_dump",
                "--no-owner",
                "--no-acl",
                "--format=custom",
                "--schema=public",
                "--no-password",
                "--snapshot=" + row["ticket"],
                "--file=" + str(path),
            )
            return state

    def empty(self) -> None:
        with psycopg.connect(self.dsn) as conn:
            used = conn.execute("""SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname NOT LIKE 'pg_%' AND n.nspname<>'information_schema' LIMIT 1""").fetchone()
            if used:
                raise ValueError("Восстановление требует отдельной пустой базы данных")

    def restore(self, path: Path, expected: Inventory, keep_shares: bool) -> None:
        self.empty()
        self.execute(
            "pg_restore",
            "--dbname=" + self.database,
            "--single-transaction",
            "--schema=public",
            "--exit-on-error",
            "--no-owner",
            "--no-privileges",
            "--no-password",
            str(path),
        )
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            state = inventory(conn)
            if (
                state.changes != expected.changes
                or state.counts != expected.counts
                or state.files != expected.files
            ):
                raise ValueError("Состав восстановленной БД отличается от снимка")
            for table in (
                "sessions",
                "invitations",
                "challenges",
                "email_codes",
                "worker_heartbeat",
                "rate_limits",
            ):
                conn.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(table)))
            if "015_staff_invites.sql" in state.changes:
                conn.execute("DELETE FROM staff_invites")
            present = conn.execute("SELECT to_regclass('public.handoffs') AS name").fetchone()
            if present and present["name"]:
                conn.execute(
                    "UPDATE handoffs SET revoked_at=now() WHERE completed_at IS NULL AND revoked_at IS NULL"
                )
            if not keep_shares:
                conn.execute("UPDATE shares SET revoked_at=now() WHERE revoked_at IS NULL")
            if "020_launch.sql" in state.changes:
                conn.execute("""UPDATE launch_reviews SET stock=false,visits=false,recovery=false,
                    disputes=false,version=version+1,updated_at=now()""")
            if "017_notices.sql" in state.changes:
                conn.execute("""UPDATE visit_notices SET state='skipped',lease=NULL,changed_at=now()
                    WHERE state IN ('pending','sending')""")
            conn.execute(
                "UPDATE jobs SET state='pending',ready_at=now(),lease=NULL WHERE state='running'"
            )
