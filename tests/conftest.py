import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from spacefit.domain.search import Scope
from spacefit.repository.db import Database, migrate


@pytest.fixture
def schema():
    dsn = os.getenv("SPACEFIT_TEST_DSN")
    if not dsn:
        pytest.skip("Требуется SPACEFIT_TEST_DSN для выделенной базы")
    name = "test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        try:
            yield make_conninfo(dsn, options=f"-csearch_path={name}")
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


@pytest.fixture
def db(schema):
    assert "001_core.sql" in migrate(schema)
    assert migrate(schema) == []
    database = Database(schema)
    try:
        with database.transaction() as conn:
            conn.execute("INSERT INTO people(id) VALUES ('alice'),('bob'),('viewer')")
            for org, person in (("north", "alice"), ("other", "bob")):
                conn.execute(
                    "INSERT INTO organizations(id,name,catalog_revision) VALUES (%s,%s,'north-42')",
                    (org, org),
                )
                for kind, project in (("private", "same"), ("catalog", "catalog")):
                    conn.execute(
                        "INSERT INTO projects(org,id,kind,name,owner_id) VALUES(%s,%s,%s,%s,%s)",
                        (org, project, kind, kind, person),
                    )
                    conn.execute(
                        "INSERT INTO project_access VALUES(%s,%s,%s,'owner')",
                        (org, project, person),
                    )
            conn.execute("INSERT INTO project_access VALUES('north','same','viewer','viewer')")
        yield database
    finally:
        database.close()


@pytest.fixture
def scope():
    return Scope(org="north", project="same", actor="alice")
