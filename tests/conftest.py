import os
import socket

import pytest

from recognition.network import Weights
from spacefit.adapters.s3 import S3Store
from spacefit.domain.search import Scope
from spacefit.repository.db import Database, migrate
from tests.support import FACTOR_TIME, failure_annotation, isolated
from training.train import train


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.failed and os.getenv("GITHUB_ACTIONS") == "true":
        message = failure_annotation(report.location, report.when)
        if message:
            print("\n" + message, flush=True)


@pytest.fixture
def factor_clock(monkeypatch):
    monkeypatch.setattr("spacefit.service.access.time", lambda: FACTOR_TIME)
    monkeypatch.setattr("spacefit.service.team.time", lambda: FACTOR_TIME)


@pytest.fixture
def schema():
    dsn = os.getenv("SPACEFIT_TEST_DSN")
    if not dsn:
        pytest.skip("Требуется SPACEFIT_TEST_DSN для выделенной базы")
    with isolated(dsn) as name:
        yield name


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


@pytest.fixture
def live(schema):
    import threading
    import time

    import httpx
    import uvicorn

    from spacefit.bootstrap import application
    from spacefit.config import Settings
    from spacefit.repository.seed import seed

    migrate(schema)
    database = Database(schema)
    seed(database, 1)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        settings = Settings(schema, f"http://127.0.0.1:{sock.getsockname()[1]}", "north")
        app = application(database, settings)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 8
            while not server.started and time.monotonic() < deadline and thread.is_alive():
                time.sleep(0.01)
            assert server.started
            with httpx.Client(base_url=settings.origin, trust_env=False) as client:
                yield client, database, settings
        finally:
            server.should_exit = True
            thread.join(4)
            database.close()


@pytest.fixture
def s3():
    if not os.getenv("SPACEFIT_S3_ENDPOINT") or not os.getenv("SPACEFIT_S3_BUCKET", "").endswith(
        "-test"
    ):
        pytest.skip("Требуется локальное хранилище S3")
    return S3Store(
        *(os.environ[f"SPACEFIT_S3_{key}"] for key in ("ENDPOINT", "BUCKET", "ACCESS", "SECRET"))
    )


@pytest.fixture(scope="session")
def vision_model(tmp_path_factory):
    directory = tmp_path_factory.mktemp("training") / "model"
    report = train(directory, groups=48, version="check-1")
    return directory, report, Weights.load(directory / "weights.npz", report["sha256"])


@pytest.fixture
def local_server():
    import threading
    import time
    from contextlib import contextmanager

    import uvicorn

    @contextmanager
    def server_for(app):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 8
                while not server.started and time.monotonic() < deadline and thread.is_alive():
                    time.sleep(0.01)
                assert server.started
                yield f"http://127.0.0.1:{sock.getsockname()[1]}"
            finally:
                server.should_exit = True
                thread.join(4)

    return server_for


@pytest.fixture
def operator(request, monkeypatch, factor_clock):
    import json
    from secrets import token_urlsafe

    import pyotp

    from spacefit.domain.views import SessionInfo
    from spacefit.repository.accounts import PgAccounts
    from spacefit.repository.staff import grant

    key = pyotp.random_base32()
    monkeypatch.setenv("SPACEFIT_TOTP_KEYS", json.dumps({"north/operator": key}))
    client, db, settings = request.getfixturevalue("live")
    info = client.post("/api/v1/session").raise_for_status().json()
    assert client.get("/api/v1/admin").status_code == 403
    email = "operator@example.com"
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO people(id,email,verified_at) VALUES('operator',%s,now())", (email,)
        )
    link = token_urlsafe(32)
    PgAccounts(db).issue(SessionInfo.model_validate(info), link, email)
    assert (
        client.post("/api/v1/auth/verify", json={"token": link}).raise_for_status().json()["actor"]
        == "operator"
    )
    with db.transaction() as conn:
        grant(conn, "north", email, "admin")
    assert client.get("/api/v1/admin").status_code == 403
    code = pyotp.TOTP(key).at(FACTOR_TIME)
    assert client.post("/api/v1/auth/factor", json={"code": code}).status_code == 204
    assert client.post("/api/v1/auth/factor", json={"code": code}).status_code == 403
    return client, db, settings


@pytest.fixture
def mailbox(monkeypatch):
    from tests.partner import mailbox_server

    with mailbox_server() as (messages, port):
        monkeypatch.setenv("SPACEFIT_SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("SPACEFIT_SMTP_PORT", str(port))
        monkeypatch.setenv("SPACEFIT_SMTP_TLS", "0")
        yield messages


@pytest.fixture
def crm(monkeypatch, request, mailbox):
    from secrets import token_urlsafe

    from tests.partner import CrmStand, serve

    partner = CrmStand()
    with serve(partner) as address:
        monkeypatch.setenv("SPACEFIT_CRM_PROFILES", partner.profile(address))
        monkeypatch.setenv("SPACEFIT_CONTACT_KEY", token_urlsafe(36))
        client, db, settings = request.getfixturevalue("operator")
        config = client.get("/api/v1/admin").raise_for_status().json()["organization"]
        config["channels"]["crm"] = "sales"
        client.put("/api/v1/admin/organization", json=config).raise_for_status()
        assert client.get("/api/v1/leads/status").json()["enabled"]
        yield client, db, settings, partner, mailbox


@pytest.fixture
def inbox(monkeypatch, request, mailbox):
    from secrets import token_urlsafe

    from tests.test_company import SETUP, request_from
    from tests.test_visits import LEADS, request_body

    monkeypatch.setenv("SPACEFIT_CONTACT_KEY", token_urlsafe(34))
    client, db, settings = request.getfixturevalue("operator")
    profile = client.get(SETUP).json()
    assert profile["inboxReady"] and not client.get(LEADS + "/status").json()["enabled"]
    change = request_from(profile)
    change["profile"]["experience"]["brand"]["timeZone"] = "Asia/Yekaterinburg"
    change["profile"]["experience"]["booking"] = {
        "internal": True,
        "opens": 600,
        "closes": 720,
        "noticeMinutes": 60,
        "daysAhead": 7,
    }
    client.put(SETUP, json=change).raise_for_status()
    worker, body = request_body(client, db, settings)
    return client, db, settings, worker, body
