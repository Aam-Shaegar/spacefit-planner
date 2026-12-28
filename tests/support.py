import re
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

FACTOR_TIME = 1_767_225_600


def failure_annotation(location: tuple[str, int | None, str], when: str) -> str | None:
    path, line, name = location
    name = name.partition("[")[0].rsplit(".", 1)[-1]
    if (
        when not in ("setup", "call", "teardown")
        or not re.fullmatch(r"tests/test_[a-z0-9_]+\.py", path)
        or not re.fullmatch(r"test_[a-zA-Z0-9_]+", name)
        or line is None
        or line < 0
    ):
        return None
    return f"::error file={path},line={line + 1}::pytest {when} {name}"


@contextmanager
def isolated(dsn: str):
    name = "test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(dsn, options=f"-csearch_path={name}")
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
