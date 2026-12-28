import json
from hashlib import sha256

import pytest
from psycopg.conninfo import conninfo_to_dict

from scripts.company_stack import Stack
from scripts.install_config import Customer, create, read_profile
from tests.certificates import certificate_pair
from tests.test_installer import customer


@pytest.mark.parametrize("mode", ["production", "staging"])
def test_profile_can_trust_a_customer_authority_without_disabling_identity_checks(
    tmp_path, mode, monkeypatch
):
    ca, public, private = certificate_pair(("db.example.org",))
    path = tmp_path / "test.pem"
    path.write_bytes(ca)
    home = tmp_path / "customers"
    app = create(
        home,
        "lake",
        "На озере",
        53880,
        mode=mode,
        customer=Customer.model_validate(customer()),
        ca_file=path,
    )
    assert app.authority == sha256(ca).hexdigest()
    directory = home / app.org / "access"
    assert (directory / "authority.pem").read_bytes() == ca
    assert (directory / "authority.pem").stat().st_mode & 0o222 == 0
    assert read_profile(home, app.org) == app
    for target in ("api", "worker", "owner", "grants", "management"):
        settings = json.loads((directory / (target + ".json")).read_text())
        dsn = conninfo_to_dict(settings["SPACEFIT_DATABASE_URL"])
        assert dsn["sslmode"] == "verify-full"
        assert dsn["sslrootcert"] == "/run/secrets/authority"
    calls: list[tuple[str, ...]] = []

    def record(*args: str, **kwargs: object) -> str:
        calls.append(args)
        return ""

    monkeypatch.setattr("scripts.company_stack.execute", record)
    Stack(app, home / app.org, "demo").compose("config", "--quiet")
    assert "deploy/authority.yaml" in calls[0]
    installed = directory / "authority.pem"
    installed.chmod(0o600)
    installed.write_bytes(public)
    installed.chmod(0o444)
    with pytest.raises(ValueError):
        read_profile(home, app.org)


def test_refuse_private_keys_leaf_certificates_and_invalid_or_linked_bundles(tmp_path):
    ca, leaf, key = certificate_pair(("db.example.org",))
    path = tmp_path / "trial.pem"
    home = tmp_path / "profiles"
    spec = Customer.model_validate(customer())
    for invalid in [b"", b"invalid", ca + key, ca + b"unexpected", leaf, ca + leaf]:
        path.write_bytes(invalid)
        with pytest.raises(ValueError):
            create(home, "lake", "На озере", 53880, mode="production", customer=spec, ca_file=path)
        assert not (home / "lake").exists()
    path.write_bytes(ca)
    link = tmp_path / "alias"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        create(home, "lake", "На озере", 53880, mode="production", customer=spec, ca_file=link)
    with pytest.raises(ValueError):
        create(home, "lake", "На озере", 53880, ca_file=path)
    assert not (home / "lake").exists()
