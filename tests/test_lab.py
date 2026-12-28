import os
from hashlib import sha256
from types import SimpleNamespace

import httpx
import pytest

from scripts import local
from scripts.fetch_tools import fetch, verified
from scripts.lab import OWNER, initialize, mailbox
from spacefit.adapters.mail import SmtpMail
from spacefit.repository.db import Database
from spacefit.service.errors import Unavailable


def test_repeated_fetch_checks_checksum_even_for_cached_file(tmp_path, monkeypatch):
    address = "https://example.invalid/tools"
    path = tmp_path / "tools"
    path.write_bytes(b"synthetic")
    checksum = sha256(path.read_bytes()).hexdigest()
    assert fetch(tmp_path, address, checksum) == path
    assert not verified(path, "0" * 64)

    def changed(args, check):
        from pathlib import Path

        Path(args[-2]).write_bytes(b"replacement")

    monkeypatch.setattr("scripts.fetch_tools.subprocess.run", changed)
    with pytest.raises(ValueError, match="сумма"):
        fetch(tmp_path, address, "0" * 64)
    assert path.read_bytes() == b"synthetic"


def test_local_mailbox_captures_mail_without_forwarding_and_removes_secrets(tmp_path):
    with mailbox(tmp_path) as env:
        port = int(env["SPACEFIT_SMTP_PORT"])
        assert (tmp_path / "factor.key").stat().st_mode & 0o077 == 0
        smtp = SmtpMail("127.0.0.1", port, "spacefit@example.invalid", "", "", False)
        smtp.send(OWNER, "Вход", "Синтетическое письмо")
        latest = tmp_path / "latest"
        assert latest.read_text().strip() == "Синтетическое письмо"
        assert latest.stat().st_mode & 0o077 == 0
        with pytest.raises(Unavailable):
            SmtpMail("127.0.0.1", port, "other@example.com", "", "", False).send(
                OWNER, "Проверка", "Другое"
            )
        assert latest.read_text().strip() == "Синтетическое письмо"
    assert not os.listdir(tmp_path)


@pytest.mark.integration
def test_prepare_can_be_repeated_without_extra_accounts(schema):
    actor = initialize(schema)
    assert initialize(schema) == actor
    db = Database(schema)
    try:
        with db.transaction() as conn:
            assert conn.execute("SELECT actor,role FROM org_roles").fetchall() == [
                {"actor": actor, "role": "admin"}
            ]
            assert conn.execute("SELECT count(*) AS n FROM units").fetchone() == {"n": 8}
            assert not conn.execute("SELECT 1 FROM sessions").fetchone()
    finally:
        db.close()


@pytest.fixture
def startup_clock(monkeypatch):
    state = SimpleNamespace(seconds=0.0, status=None, calls=0)

    def advance(duration):
        state.seconds += duration

    monkeypatch.setattr(
        local, "time", SimpleNamespace(monotonic=lambda: state.seconds, sleep=advance)
    )
    state.poll = lambda: state.status
    return state


def test_slow_boot_waits_for_ready_after_initial_refusal(startup_clock, monkeypatch, capsys):
    def get(client, url):
        startup_clock.calls += 1
        if startup_clock.calls == 1:
            raise httpx.ConnectError("unavailable")
        return httpx.Response(200 if startup_clock.seconds >= 31 else 503)

    monkeypatch.setattr(httpx.Client, "get", get)
    local.wait_ready(startup_clock, "http://127.0.0.1/health/ready", service="API")
    assert 31 <= startup_clock.seconds < 32
    assert capsys.readouterr().err.count("API") == 1


def test_readiness_distinguishes_exit_before_first_probe(startup_clock, monkeypatch):
    startup_clock.status = 7
    monkeypatch.setattr(httpx.Client, "get", lambda *args: pytest.fail("Процесс уже остановлен"))
    with pytest.raises(RuntimeError, match="API.*код 7"):
        local.wait_ready(startup_clock, "http://127.0.0.1/", service="API")
    assert startup_clock.seconds == 0


@pytest.mark.parametrize("reply, detail", [(503, "HTTP 503"), (None, "ConnectTimeout")])
def test_readiness_timeout_explains_last_failure_without_payload(
    startup_clock, monkeypatch, capsys, reply, detail
):
    def get(client, url):
        if reply is None:
            raise httpx.ConnectTimeout("private message")
        return httpx.Response(reply, text="private message")

    monkeypatch.setattr(httpx.Client, "get", get)
    with pytest.raises(RuntimeError, match="API.*120 с.*" + detail) as timeout:
        local.wait_ready(startup_clock, "http://127.0.0.1/private", service="API")
    assert 120 <= startup_clock.seconds < 121
    assert "private" not in str(timeout.value) + capsys.readouterr().err


def test_storage_denies_anonymous_read_when_ready(startup_clock, monkeypatch, capsys):
    monkeypatch.setattr(httpx.Client, "get", lambda *args: httpx.Response(403))
    local.wait_ready(startup_clock, "http://127.0.0.1/", (401, 403), service="S3")
    assert startup_clock.seconds == 0
    assert not capsys.readouterr().err
