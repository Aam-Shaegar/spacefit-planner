import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

import pytest

from scripts.company import load
from scripts.connections import activate_changes, prepare, show
from scripts.install_config import Customer, create, read_profile, write_private
from tests.test_connections import proposal, switcher
from tests.test_installer import customer


@pytest.fixture
def case(tmp_path, monkeypatch):
    if not shutil.which("age") or not shutil.which("age-keygen"):
        pytest.skip("Нужны age и age-keygen")
    private = tmp_path / "identity"
    recipient = tmp_path / "recipient"
    for args in (["-o", str(private)], ["-y", "-o", str(recipient), str(private)]):
        subprocess.run(["age-keygen", *args], check=True, capture_output=True)
    home = tmp_path / "original"
    org = "lake"
    create(
        home, org, "На озере", 53772, mode="staging", customer=Customer.model_validate(customer())
    )
    write_private(
        home / org / "running.json", {"version": "5" * 20, "images": {"service": "correct"}}
    )
    write_private(home / org / "first.json", {"code": token_urlsafe(34)})
    document = tmp_path / "add.json"
    write_private(document, proposal())
    switcher(monkeypatch)
    first = load(home, org)
    activate_changes(first, prepare(first, document))
    return load(home, org), private, recipient, tmp_path / "profile.age", tmp_path / "target"


def mounted(stack, name):
    return json.loads((stack.root / stack.app.access / (name + ".json")).read_bytes())


def test_cli_seals_active_access_only_and_restores_to_unoccupied_directory(case):
    stack, private, recipient, archive, home = case
    cli = [sys.executable, "-m", "scripts.company", "--home"]
    stored = subprocess.run(
        [*cli, stack.root.parent, "seal", "lake", "--output", archive, "--recipient", recipient],
        capture_output=True,
        check=True,
    )
    receipt = json.loads(stored.stdout)
    assert receipt == {
        "org": "lake",
        "sha256": sha256(archive.read_bytes()).hexdigest(),
        "bytes": archive.stat().st_size,
    }
    assert archive.stat().st_mode & 0o077 == 0
    restored = subprocess.run(
        [
            *cli,
            home,
            "unseal",
            "lake",
            "--archive",
            archive,
            "--identity",
            private,
            "--sha256",
            receipt["sha256"],
        ],
        capture_output=True,
        check=True,
    )
    both = stored.stdout + stored.stderr + restored.stdout + restored.stderr + archive.read_bytes()
    sensitive = mounted(stack, "api")
    assert all(value.encode() not in both for value in sensitive.values())
    assert b"example.org" not in both
    result = load(home, "lake")
    assert result.app.restored and result.app.mode == "staging"
    assert result.app.project == stack.app.project
    assert result.app.access == "access" and not result.app.previous_access
    assert {p.name for p in result.root.iterdir()} == {"profile.json", "access"}
    assert (
        show(result)
        == show(stack)
        == {"crm": ["office"], "payments": ["billing"], "stock": ["erp"]}
    )
    for name in ("api", "worker", "owner", "grants", "management"):
        assert mounted(stack, name) == mounted(result, name)
    assert not (home / "lake" / "first.json").exists()


def test_transfer_to_new_services_preserves_binding_and_enrollment_keys(case):
    from scripts.profile_vault import seal, unseal

    stack, private, recipient, archive, home = case
    receipt = seal(stack, archive, recipient)
    updated = customer()
    updated["database"].update(host="other.example.org", name="newdb")
    updated["storage"]["bucket"] = "new-files"
    next_config = Customer.model_validate(updated)
    app = unseal(
        home,
        "lake",
        archive,
        private,
        receipt["sha256"],
        customer=next_config,
        port=54119,
        subnet="10.200.5.0/28",
    )
    assert app.bucket == "new-files" and app.org == "lake" and app.project == stack.app.project
    assert app.port == 54119 and app.subnet == "10.200.5.0/28"
    restored = load(home, app.org)
    api = mounted(restored, "api")
    assert "other.example.org" in api["SPACEFIT_DATABASE_URL"]
    assert api["SPACEFIT_S3_ACCESS"] == updated["storage"]["access"]
    assert api["SPACEFIT_SMTP_PASSWORD"] == updated["email"]["password"]
    for field in ("SPACEFIT_ENROLLMENT_KEY", "SPACEFIT_CONTACT_KEY", "SPACEFIT_PAYMENT_PROFILES"):
        assert api[field] == mounted(stack, "api")[field]
        assert field not in mounted(restored, "worker") or field == "SPACEFIT_CONTACT_KEY"
    assert show(restored) == show(stack)


@pytest.mark.parametrize(
    "reason",
    [
        "digest",
        "target",
        "organization",
        "origin",
        "admin",
        "port",
        "bucket",
        "permissions",
        "corrupt",
    ],
)
def test_failed_recovery_does_not_change_any_existing_site(case, reason):
    from scripts.profile_vault import seal, unseal

    stack, private, recipient, archive, home = case
    receipt = seal(stack, archive, recipient)
    digest = receipt["sha256"]
    org = "lake"
    update = None
    home.mkdir(mode=0o700)
    if reason == "digest":
        digest = "a" * 64
    if reason == "target":
        home = stack.root.parent
    if reason == "organization":
        org = "other"
    if reason in ("origin", "admin"):
        data = customer()
        data[reason] = "other@example.org" if reason == "admin" else "https://new.example.org"
        update = Customer.model_validate(data)
    if reason == "port":
        create(home, "other", "Другой", stack.app.port)
    if reason == "bucket":
        data = customer()
        data["origin"] = "https://new.example.org"
        create(
            home,
            "other",
            "Другой",
            53535,
            mode="production",
            customer=Customer.model_validate(data),
        )
    if reason == "permissions":
        private.chmod(0o644)
    if reason == "corrupt":
        archive.write_bytes(archive.read_bytes()[:-25])
        digest = sha256(archive.read_bytes()).hexdigest()
    before = set(home.rglob("*"))
    with pytest.raises(ValueError):
        unseal(home, org, archive, private, digest, customer=update)
    assert set(home.rglob("*")) == before
    assert read_profile(stack.root.parent, "lake") == stack.app


def test_sealing_excludes_development_partial_switch_or_replacement(case):
    from scripts.profile_vault import seal

    stack, _, recipient, archive, home = case
    create(home, "other", "Демо", 51855)
    with pytest.raises(ValueError):
        seal(load(home, "other"), archive, recipient)
    assert not archive.exists()
    seal(stack, archive, recipient)
    original = archive.read_bytes()
    with pytest.raises(ValueError):
        seal(stack, archive, recipient)
    assert archive.read_bytes() == original
    write_private(stack.root / "switch.json", {})
    with pytest.raises(ValueError):
        seal(stack, home / "second.age", recipient)
    assert not (home / "second.age").exists()


def test_invalid_recipient_and_extra_mount_prevent_output(case):
    from scripts.profile_vault import seal

    stack, _, recipient, archive, home = case
    fake = Path(home.parent / "other.pub")
    fake.write_text("invalid")
    with pytest.raises(ValueError):
        seal(stack, archive, fake)
    write_private(stack.root / stack.app.access / "unexpected.json", {}, mount=True)
    with pytest.raises(ValueError):
        seal(stack, archive, recipient)
    assert not archive.exists()


def test_closed_check_leaves_no_secrets_and_can_use_new_authority(case, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from scripts.profile_vault import seal, unseal
    from tests.certificates import certificate_pair

    class Tomorrow(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return datetime.now(tz) + timedelta(days=1)

    _, private, recipient, archive, home = case
    base = home.parent
    authority = base / "issuer.pem"
    authority.write_bytes(certificate_pair(("mail.example.org",))[0])
    other = base / "separate"
    create(
        other,
        "bank",
        "Набережная",
        51113,
        mode="production",
        customer=Customer.model_validate(customer()),
        ca_file=authority,
    )
    stack = load(other, "bank")
    digest = seal(stack, archive, recipient)["sha256"]
    assert (
        unseal(home, "bank", archive, private, digest, check=True).authority == stack.app.authority
    )
    assert not home.exists()
    monkeypatch.setattr("scripts.install_config.datetime", Tomorrow)
    with pytest.raises(ValueError):
        unseal(home, "bank", archive, private, digest)
    assert not home.exists()
    monkeypatch.setattr("tests.certificates.datetime", Tomorrow)
    authority.write_bytes(certificate_pair(("mail.example.org",))[0])
    updated = unseal(home, "bank", archive, private, digest, ca_file=authority)
    assert updated.authority == sha256(authority.read_bytes()).hexdigest()
    assert updated.authority != stack.app.authority


def test_recovery_rechecks_authorization_of_all_processes(case):
    from scripts.profile_vault import snapshot, transform, unseal

    stack, private, recipient, archive, home = case
    draft = snapshot(stack)
    draft.files["worker"]["SPACEFIT_SMTP_PASSWORD"] = draft.files["api"]["SPACEFIT_SMTP_PASSWORD"]
    sealed = transform(draft.model_dump_json().encode(), "--encrypt", "-R", str(recipient))
    archive.write_bytes(sealed)
    archive.chmod(0o600)
    with pytest.raises(ValueError, match="Содержимое"):
        unseal(home, "lake", archive, private, sha256(sealed).hexdigest())
    assert not home.exists()
