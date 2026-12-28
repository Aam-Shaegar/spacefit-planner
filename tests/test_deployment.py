import json
import os
import shutil
import sys
from contextlib import closing
from secrets import token_urlsafe

import httpx
import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from psycopg.errors import InsufficientPrivilege

from scripts.local import api, free_port, postgres
from spacefit.config import Settings
from spacefit.domain.handoff import HandoffRequest
from spacefit.domain.search import Scope
from spacefit.repository.db import Database, migrate
from spacefit.repository.handoff import PgCustody, PgHandoffs
from spacefit.repository.identity import PgIdentity, fingerprint
from spacefit.repository.reconciliation import registers
from spacefit.repository.seed import seed
from spacefit.repository.stock import revise_stock
from spacefit.roles import configure, main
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
    for proxies in ("*", "0.0.0.0", "224.1.1.1", "192.0.2.0/24", "proxy", "127.0.0.1,"):
        monkeypatch.setenv("SPACEFIT_TRUSTED_PROXIES", proxies)
        with pytest.raises(ValueError, match="IP"):
            Settings.load()
    monkeypatch.setenv("SPACEFIT_TRUSTED_PROXIES", "192.0.2.4, ::1")
    assert Settings.load().trusted_proxies == ("192.0.2.4", "::1")
    monkeypatch.delenv("SPACEFIT_TRUSTED_PROXIES")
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
            owner.execute("CREATE ROLE office LOGIN")
            owner.execute("GRANT TRUNCATE ON audit TO api_runtime")
            owner.execute("GRANT SELECT(email) ON people TO reader")
        monkeypatch.setenv("SPACEFIT_ENV", "development")
        monkeypatch.setenv("SPACEFIT_ORIGIN", "http://localhost")
        monkeypatch.setenv("SPACEFIT_ORG", "north")
        monkeypatch.setenv("SPACEFIT_DATABASE_URL", dsn)
        monkeypatch.delenv("SPACEFIT_CONFIG_FILE", raising=False)
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "spacefit.roles",
                "--runtime",
                "api_runtime",
                "--reader",
                "reader",
                "--custodian",
                "office",
            ],
        )
        main()
        runtime = make_conninfo(dsn, user="api_runtime")
        observer = make_conninfo(dsn, user="reader")
        with closing(Database(runtime)) as db:
            assert PgIdentity(db).guest("north", token_urlsafe(36)).projects
            with db.transaction() as conn:
                revise_stock(conn, "north")
                assert conn.execute(
                    "SELECT stock_version FROM organizations WHERE id='north'"
                ).fetchone() == {"stock_version": 1}
        with psycopg.connect(dsn) as owner:
            owner.execute(
                "UPDATE people SET email='admin@example.com',verified_at=now() WHERE id='fixture'"
            )
            owner.execute("INSERT INTO org_roles(org,actor,role) VALUES('north','fixture','admin')")
        with (
            closing(Database(runtime)) as app,
            closing(Database(make_conninfo(dsn, user="office"))) as vault,
        ):
            permissions = PgHandoffs(app)
            office = PgCustody(vault)
            scope = Scope(org="north", project="catalog", actor="fixture")
            revision = permissions.list_handoffs(scope).revision
            for key, action in (
                ("transfer", "export"),
                ("pause", "suspend"),
                ("unused", "suspend"),
            ):
                permissions.prepare_handoff(
                    scope,
                    HandoffRequest.model_validate(
                        {
                            "id": key,
                            "kind": action,
                            "revision": revision,
                            "recipientDigest": "2" * 64 if action == "export" else None,
                        }
                    ),
                )
            permissions.revoke_handoff(scope, "unused")
            body: list[dict[str, dict[str, int]]] = []

            def capture(rows):
                body.extend(json.loads(row) for row in rows)
                return "5" * 64

            assert office.export("north", "transfer", "2" * 64, capture) == "5" * 64
            assert body[-1]["counts"]["unit"] == 2
            assert not office.suspend("north", "pause").waiting
            office.resume("north", "pause")
            assert {item.state for item in permissions.list_handoffs(scope).requests} == {
                "complete",
                "revoked",
                "resumed",
            }
        data, issues = registers(observer, "north")
        assert data.org == "north" and not issues
        for connection, statements in (
            (
                make_conninfo(dsn, user="office"),
                [
                    "UPDATE organizations SET stock_version=1",
                    "SELECT body FROM plan_revisions",
                    "SELECT email FROM people",
                    "SELECT actor FROM leads",
                    "INSERT INTO handoffs(org) VALUES('north')",
                    "UPDATE org_roles SET role='admin'",
                    "UPDATE handoffs SET recipient_digest=NULL",
                    "SELECT digest FROM sessions",
                ],
            ),
            (
                runtime,
                [
                    "DELETE FROM audit",
                    "TRUNCATE audit",
                    "UPDATE schema_changes SET digest=''",
                    "DELETE FROM payment_receipts",
                    "CREATE TABLE foreign_table(id int)",
                    "UPDATE ledger SET units=2",
                    "DELETE FROM handoffs",
                    "UPDATE handoffs SET completed_at=now()",
                    "UPDATE organizations SET enabled=false",
                ],
            ),
            (
                observer,
                [
                    "SELECT email FROM people",
                    "UPDATE organizations SET stock_version=1",
                    "SELECT email FROM leads",
                    "SELECT payload FROM events",
                    "UPDATE orders SET status='paid'",
                    "DELETE FROM leads",
                    "SELECT digest FROM sessions",
                ],
            ),
        ):
            with psycopg.connect(connection, autocommit=True) as restricted:
                for query in statements:
                    with pytest.raises(InsufficientPrivilege):
                        restricted.execute(query)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("trusted", "expected"),
    [("", "127.0.0.1"), ("192.0.2.22", "127.0.0.1"), ("127.0.0.1", "192.0.2.11")],
)
def test_proxy_only_changes_client_limits_for_configured_peer(live, trusted, expected):
    _, db, settings = live
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    env = {
        "SPACEFIT_ENV": "development",
        "SPACEFIT_DATABASE_URL": settings.dsn,
        "SPACEFIT_ORIGIN": origin,
        "SPACEFIT_ORG": "north",
        "SPACEFIT_TRUSTED_PROXIES": trusted,
    }
    with api(env, port), httpx.Client(base_url=origin, trust_env=False) as client:
        client.post("/api/v1/session", headers={"X-Forwarded-For": "192.0.2.11"}).raise_for_status()
        with db.transaction() as conn:
            keys = conn.execute("SELECT key FROM rate_limits").fetchall()
            assert keys == [{"key": fingerprint("guest/" + expected)}]
