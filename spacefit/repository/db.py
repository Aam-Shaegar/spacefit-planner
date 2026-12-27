from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from spacefit.domain.model import Value
from spacefit.domain.search import Scope
from spacefit.service.errors import Forbidden, Missing

Connection = psycopg.Connection[DictRow]


def uid() -> str:
    return uuid4().hex


def json_value(value: Value) -> Jsonb:
    return Jsonb(value.model_dump(mode="json", by_alias=True))


def migrate(
    dsn: str, *, installation: tuple[str, str] | None = None, existing: bool = False
) -> list[str]:
    applied = []
    with psycopg.connect(dsn) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('spacefit.migrations'))")
        if installation:
            schema = conn.execute(
                "SELECT current_schema(),to_regclass('spacefit_installation'),EXISTS(SELECT 1 FROM pg_tables WHERE schemaname=current_schema())"
            ).fetchone()
            if not schema or schema[0] != "public":
                raise ValueError("Для отдельной установки нужна схема public")
            if existing and not schema[2]:
                raise ValueError("Сначала восстановите базу этой установки")
            if schema[2] and (
                not schema[1]
                or conn.execute("SELECT org,instance FROM spacefit_installation").fetchall()
                != [installation]
            ):
                raise ValueError("Выберите отдельную пустую базу или профиль этой установки")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_changes (file text PRIMARY KEY, digest text NOT NULL, applied_at timestamptz DEFAULT now())"
        )
        for path in sorted((Path(__file__).resolve().parents[2] / "migrations").glob("*.sql")):
            sql = path.read_bytes()
            digest = sha256(sql).hexdigest()
            current = conn.execute(
                "SELECT digest FROM schema_changes WHERE file=%s", (path.name,)
            ).fetchone()
            if current:
                if current[0] != digest:
                    raise RuntimeError(f"Изменена применённая миграция {path.name}")
                continue
            conn.execute(sql.decode())
            conn.execute(
                "INSERT INTO schema_changes(file,digest) VALUES(%s,%s)", (path.name, digest)
            )
            applied.append(path.name)
        if installation:
            conn.execute(
                "INSERT INTO spacefit_installation(org,instance) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                installation,
            )
    return applied


class Database:
    def __init__(self, dsn: str, size: int = 8):
        self.pool = ConnectionPool[Connection](
            dsn,
            min_size=1,
            max_size=size,
            timeout=5,
            kwargs={"row_factory": dict_row, "connect_timeout": 5},
            open=False,
            check=ConnectionPool.check_connection,
        )
        self.pool.open(wait=True, timeout=10)

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SET LOCAL statement_timeout = '10s'")
            yield conn

    def close(self) -> None:
        self.pool.close()


def access(conn: Connection, scope: Scope, write: bool = False, *, lock: bool = False) -> str:
    query = """
        SELECT a.role FROM projects p
        JOIN project_access a ON (a.org,a.project)=(p.org,p.id)
        JOIN organizations o ON o.id=p.org
        WHERE p.org=%s AND p.id=%s AND a.actor=%s AND o.enabled
        AND (p.expires_at IS NULL OR p.expires_at>now())
    """
    if lock:
        query += " FOR UPDATE OF p"
    if write:
        query += " FOR KEY SHARE OF o"
    row = conn.execute(query, (scope.org, scope.project, scope.actor)).fetchone()
    if not row:
        raise Missing("Проект недоступен")
    if write and row["role"] == "viewer":
        raise Forbidden("Только просмотр")
    return str(row["role"])


def audit(conn: Connection, scope: Scope, action: str, subject: str) -> None:
    conn.execute(
        "INSERT INTO audit(org,project,actor,action,subject) VALUES(%s,%s,%s,%s,%s)",
        (scope.org, scope.project, scope.actor, action, subject),
    )
