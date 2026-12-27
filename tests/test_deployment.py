import json
import os
import shutil
from contextlib import closing
from secrets import token_urlsafe

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg.errors import InsufficientPrivilege

from scripts.local import postgres
from spacefit.config import Settings
from spacefit.repository.db import Database, migrate
from spacefit.repository.identity import PgIdentity
from spacefit.repository.reconciliation import registers
from spacefit.repository.seed import seed
from spacefit.roles import configure
from spacefit.runtime import read_secrets


def test_restricted_config_per_process_and_no_partial_changes(tmp_path, monkeypatch):
    address = tmp_path / "access"
    monkeypatch.setenv("SPACEFIT_CONFIG_FILE", str(address))
    monkeypatch.delenv("SPACEFIT_ML_KEY", raising=False)
    value = token_urlsafe(34)
    for payload in (
        {"SPACEFIT_ML_KEY": value, "SPACEFIT_S3_SECRET": value},
        {"PATH": value},
        {"SPACEFIT_DATABASE_URL": value},
        {"SPACEFIT_ML_KEY": False},
        {"SPACEFIT_ML_KEY": "x\0y"},
    ):
        address.write_text(json.dumps(payload))
        with pytest.raises(ValueError) as error:
            read_secrets("ml")
        assert value not in str(error.value)
        assert not os.getenv("SPACEFIT_ML_KEY")
    address.write_text(json.dumps({"SPACEFIT_ML_KEY": value}))
    read_secrets("ml")
    assert os.environ["SPACEFIT_ML_KEY"] == value
    with pytest.raises(ValueError):
        read_secrets("ml")


def test_production_database_transport_and_resource_bounds(monkeypatch):
    monkeypatch.setenv("SPACEFIT_ENV", "staging")
    monkeypatch.setenv("SPACEFIT_ORG", "north")
    monkeypatch.setenv("SPACEFIT_ORIGIN", "https://catalog.example.com")
    for dsn in ("host=db", "host=db sslmode=require", "host=/tmp,db", "invalid"):
        monkeypatch.setenv("SPACEFIT_DATABASE_URL", dsn)
        with pytest.raises(ValueError, match="PostgreSQL"):
            Settings.load()
    monkeypatch.setenv("SPACEFIT_DATABASE_URL", "host=db sslmode=verify-full")
    for workers in ("0", "65"):
        monkeypatch.setenv("SPACEFIT_WORKERS", workers)
        with pytest.raises(ValueError):
            Settings.load()
    monkeypatch.setenv("SPACEFIT_WORKERS", "1")
    assert Settings.load().workers == 1
    monkeypatch.setenv("SPACEFIT_ORIGIN", "http://localhost")
    with pytest.raises(ValueError):
        Settings.load()
    monkeypatch.setenv("SPACEFIT_ENV", "development")
    assert Settings.load().origin == "http://localhost"
    for origin in ("ftp://localhost", "http://localhost:0", "http://@localhost", "http://host"):
        monkeypatch.setenv("SPACEFIT_ORIGIN", origin)
        with pytest.raises(ValueError):
            Settings.load()


@pytest.mark.integration
def test_runtime_cannot_change_schema_or_journal_and_reader_cannot_see_contacts(
    tmp_path, monkeypatch
):
    if os.getuid() == 0 or not all(map(shutil.which, ("initdb", "pg_ctl"))):
        pytest.skip("Нужен сервер PostgreSQL в PATH и пользователь без прав root")
    with postgres(tmp_path) as dsn:
        migrate(dsn)
        with closing(Database(dsn)) as db:
            seed(db, 1)
        monkeypatch.setenv("SPACEFIT_RUNTIME_PASSWORD", token_urlsafe(36))
        monkeypatch.setenv("SPACEFIT_READER_PASSWORD", token_urlsafe(36))
        with pytest.raises(ValueError):
            configure(dsn, "api_runtime", "reader")
        with pytest.raises(ValueError):
            configure(dsn, "spacefit", "reader", local=True)
        configure(dsn, "api_runtime", "reader", local=True)
        configure(dsn, "api_runtime", "reader")
        with psycopg.connect(dsn) as owner:
            owner.execute("ALTER ROLE api_runtime NOLOGIN")
        with pytest.raises(ValueError):
            configure(dsn, "api_runtime", "reader")
        with psycopg.connect(dsn) as owner:
            owner.execute("ALTER ROLE api_runtime LOGIN")
            owner.execute("GRANT TRUNCATE ON audit TO api_runtime")
            owner.execute("GRANT SELECT(email) ON people TO reader")
        configure(dsn, "api_runtime", "reader")
        runtime = make_conninfo(dsn, user="api_runtime")
        observer = make_conninfo(dsn, user="reader")
        with closing(Database(runtime)) as db:
            assert PgIdentity(db).guest("north", token_urlsafe(36)).projects
        data, issues = registers(observer, "north")
        assert data.org == "north" and not issues
        for connection, statements in (
            (
                runtime,
                [
                    "DELETE FROM audit",
                    "TRUNCATE audit",
                    "UPDATE schema_changes SET digest=''",
                    "DELETE FROM payment_receipts",
                    "CREATE TABLE foreign_table(id int)",
                    "UPDATE ledger SET units=2",
                ],
            ),
            (
                observer,
                [
                    "SELECT email FROM people",
                    "SELECT email FROM leads",
                    "SELECT payload FROM events",
                    "UPDATE orders SET status='paid'",
                    "DELETE FROM leads",
                    "SELECT digest FROM sessions",
                ],
            ),
        ):
            with psycopg.connect(connection, autocommit=True) as conn:
                for query in statements:
                    with pytest.raises(InsufficientPrivilege):
                        conn.execute(query)
