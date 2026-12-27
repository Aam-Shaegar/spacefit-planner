import os
from hashlib import sha256

import pytest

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
            assert conn.execute("SELECT count(*) AS n FROM units").fetchone()["n"] == 8
            assert not conn.execute("SELECT 1 FROM sessions").fetchone()
    finally:
        db.close()
