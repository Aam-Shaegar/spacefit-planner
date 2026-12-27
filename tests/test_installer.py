import json
from secrets import token_urlsafe

import pytest

from scripts.install_config import Customer, Installation, create, read_customer, read_profile
from spacefit.runtime import ACCESS


def customer():
    return dict(
        origin="https://plans.example.org",
        admin="owner@example.org",
        database=dict(
            host="db.example.org",
            name="catalog",
            owner="manager",
            owner_password=token_urlsafe(34),
            runtime="catalog_api",
            runtime_password=token_urlsafe(34),
            reader="catalog_reports",
        ),
        storage=dict(
            endpoint="https://objects.example.org",
            bucket="catalog-files",
            access=token_urlsafe(20),
            secret=token_urlsafe(34),
            worker_access=token_urlsafe(20),
            worker_secret=token_urlsafe(34),
        ),
        email=dict(
            host="mail.example.org",
            sender="post@example.org",
            username="worker",
            password=token_urlsafe(34),
        ),
    )


def test_local_installs_separate_credentials_and_do_not_seed(tmp_path):
    a = create(tmp_path, "lake", "На озере", 53880)
    b = create(tmp_path, "hill", "На холме", 53881)
    assert a.org == "lake" and a.mode == "development" and a.origin == "http://127.0.0.1:53880"
    assert a.project != b.project and a.name != b.name
    assert a == read_profile(tmp_path, "lake")
    for folder in ("lake", "hill"):
        root = tmp_path / folder
        assert root.stat().st_mode & 0o077 == 0
        assert (root / "access").stat().st_mode & 0o077 == 0
        assert not (root / "first.json").exists()
        for filename, component in (
            ("api", "api"),
            ("worker", "worker"),
            ("management", "manage"),
            ("grants", "roles"),
            ("owner", "migrate"),
        ):
            data = json.loads((root / "access" / (filename + ".json")).read_text())
            assert set(data) <= ACCESS[component]
    for key in (
        "SPACEFIT_DATABASE_URL",
        "SPACEFIT_CONTACT_KEY",
        "SPACEFIT_ENROLLMENT_KEY",
        "SPACEFIT_S3_SECRET",
    ):
        values = [
            json.loads((tmp_path / item / "access" / "api.json").read_text())[key]
            for item in ("lake", "hill")
        ]
        assert len(set(values)) == 2
        assert all(value not in repr(a) for value in values)
    with pytest.raises(ValueError):
        create(tmp_path, "lake", "Другая", 53711)
    assert read_profile(tmp_path, "lake") == a
    with pytest.raises(ValueError):
        create(tmp_path, "other", "Другая", 53881)


def test_customer_setup_private_input_real_endpoints_and_no_secret_in_manifest(tmp_path):
    raw = customer()
    file = tmp_path / "input.json"
    file.write_text(json.dumps(raw))
    file.chmod(0o644)
    with pytest.raises(ValueError):
        read_customer(file)
    file.chmod(0o600)
    spec = read_customer(file)
    app = create(tmp_path, "lake", "Квартиры у озера", 53111, mode="production", customer=spec)
    assert app.mode == "production" and app.origin == raw["origin"]
    root = tmp_path / "lake"
    assert not (root / "access" / "postgres").exists()
    assert not (root / "access" / "storage").exists()
    api = json.loads((root / "access" / "api.json").read_text())
    worker = json.loads((root / "access" / "worker.json").read_text())
    assert api["SPACEFIT_S3_ACCESS"] != worker["SPACEFIT_S3_ACCESS"]
    assert "sslmode=verify-full" in api["SPACEFIT_DATABASE_URL"]
    assert "SPACEFIT_SMTP_PASSWORD" not in worker
    for secret in (
        raw["database"]["owner_password"],
        raw["email"]["password"],
        raw["storage"]["secret"],
    ):
        assert secret not in repr(spec) + repr(app) + (root / "profile.json").read_text()


@pytest.mark.parametrize(
    "slug", [".", "../outside", "NORTH", "таблица", "a/b", "a" * 80, "x\nspace"]
)
def test_profile_paths_do_not_escape(tmp_path, slug):
    with pytest.raises(ValueError):
        create(tmp_path, slug, "Количество", 51001)


def test_production_validation_and_no_demo_downgrade(tmp_path):
    with pytest.raises(ValueError):
        create(tmp_path, "region", "Объект", 51899, mode="production")
    with pytest.raises(ValueError):
        create(tmp_path, "region", "Объект", 51899, customer=Customer.model_validate(customer()))
    for field, name, value in (
        ("database", "host", "bad host"),
        ("storage", "endpoint", "http://s3.example.org"),
        ("database", "runtime", "manager"),
        ("email", "host", "smtp://mail"),
        ("storage", "bucket", "../other"),
    ):
        raw = customer()
        raw[field][name] = value
        with pytest.raises(ValueError):
            Customer.model_validate(raw)
    app = create(tmp_path, "lake", "На озере", 53880)
    with pytest.raises(ValueError):
        Installation.model_validate({**app.model_dump(), "mode": "production"})
    (tmp_path / "lake" / "access").chmod(0o755)
    with pytest.raises(ValueError):
        read_profile(tmp_path, "lake")


def test_preview_is_explicit_local_only_and_expires(tmp_path, monkeypatch):
    from spacefit.adapters.preview import PreviewMail
    from spacefit.config import Settings
    from spacefit.service.errors import Missing

    monkeypatch.delenv("SPACEFIT_SMTP_HOST", raising=False)
    for mode in ("production", "staging"):
        with pytest.raises(ValueError):
            PreviewMail(Settings("", "http://127.0.0.1:51880", "demo", mode), tmp_path)
    local = Settings("", "http://127.0.0.1:51880", "demo")
    inbox = PreviewMail(local, tmp_path)
    inbox.send("demo@example.com", "Письмо", "первое")
    inbox.send("demo@example.com", "Письмо", "второе")
    assert inbox.last("DEMO@example.com")["body"] == "второе"
    with pytest.raises(Missing):
        inbox.last("other@example.com")
    monkeypatch.setattr("spacefit.adapters.preview.time.time", lambda: 10**12)
    with pytest.raises(Missing):
        inbox.last("demo@example.com")
    monkeypatch.setenv("SPACEFIT_SMTP_HOST", "smtp.example.org")
    with pytest.raises(ValueError):
        PreviewMail(local, tmp_path)


@pytest.mark.integration
def test_bound_database_allows_only_same_installation():
    import shutil
    from contextlib import closing
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import psycopg

    from scripts.local import postgres
    from spacefit.commission import ensure
    from spacefit.repository.db import Database, migrate

    if not shutil.which("initdb"):
        pytest.skip("Нужны утилиты PostgreSQL")
    with TemporaryDirectory(prefix="sf-company-", dir="/tmp") as work, postgres(Path(work)) as dsn:
        binding = ("lake", "instance")
        with psycopg.connect(dsn) as conn:
            conn.execute("CREATE TABLE unrelated(n int)")
        with pytest.raises(ValueError):
            migrate(dsn, installation=binding)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('schema_changes')").fetchone() == (None,)
            conn.execute("DROP TABLE unrelated")
        with pytest.raises(ValueError, match="восстановите базу"):
            migrate(dsn, installation=binding, existing=True)
        assert "016_installation.sql" in migrate(dsn, installation=binding)
        assert not migrate(dsn, installation=binding, existing=True)
        assert not migrate(dsn, installation=binding)
        for other in (("hill", "instance"), ("lake", "another")):
            with pytest.raises(ValueError):
                migrate(dsn, installation=other)
        with closing(Database(dsn)) as db:
            for _ in range(2):
                assert ensure(db, *binding, "Компания") == {
                    "activated": False,
                    "pending": False,
                    "units": 0,
                    "requires": {"crm": [], "payments": []},
                }
            with pytest.raises(ValueError):
                ensure(db, "hill", "instance", "Компания")


def test_production_compose_does_not_inherit_mailbox_or_development_services(tmp_path, monkeypatch):
    from scripts.company_stack import Stack

    app = create(
        tmp_path,
        "lake",
        "На озере",
        53222,
        mode="staging",
        customer=Customer.model_validate(customer()),
    )
    stack = Stack(app, tmp_path / app.org, "demo")
    calls = []

    def record(*args, **kwargs):
        calls.append((args, kwargs))
        return ""

    monkeypatch.setattr("scripts.company_stack.execute", record)
    stack.compose("config", "--quiet")
    command, kwargs = calls[0]
    assert "deploy/development.yaml" not in command and "deploy/preview.yaml" not in command
    assert "SF_ML_URL" not in kwargs["env"]
    with pytest.raises(ValueError):
        stack.letter("example@example.org")


def test_guided_configuration_keeps_secrets_off_screen(monkeypatch, capsys):
    import sys

    from scripts.install_config import questionnaire

    raw = customer()
    db, store, email = (raw[key] for key in ("database", "storage", "email"))
    answers = iter(
        [
            raw["origin"],
            raw["admin"],
            "",
            db["host"],
            "invalid",
            "",
            db["name"],
            db["owner"],
            db["runtime"],
            db["reader"],
            "",
            store["endpoint"],
            store["bucket"],
            "",
            email["host"],
            "",
            email["sender"],
            email["username"],
        ]
    )
    values = [
        db["owner_password"],
        db["runtime_password"],
        store["access"],
        store["secret"],
        store["worker_access"],
        store["worker_secret"],
        email["password"],
    ]
    passwords = iter(values)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda _: next(passwords))
    config = questionnaire()
    assert config == Customer.model_validate(raw)
    output = capsys.readouterr().out
    assert all(value not in output for value in values)


def test_update_restores_last_working_images_without_losing_profile(tmp_path, monkeypatch):
    from scripts.company import deploy, load, rollback
    from scripts.company_stack import Stack

    app = create(tmp_path, "lake", "На озере", 53880)
    root = tmp_path / app.org
    first = Stack(app, root, "1" * 20)
    second = Stack(app, root, "2" * 20)
    calls = []

    monkeypatch.setattr(Stack, "compose", lambda *a, **kw: "")
    monkeypatch.setattr(Stack, "commission", lambda *a, **kw: {"migrations": []})
    monkeypatch.setattr("scripts.company.activate", lambda stack: calls.append(stack.version))
    monkeypatch.setattr("scripts.company.access", lambda stack: {"activated": True})
    monkeypatch.setattr(
        "scripts.company.build",
        lambda version, local, force: {"app-" + version: "sha256:" + version},
    )
    monkeypatch.setattr("scripts.company.resolve", lambda name: "sha256:" + name[4:])

    def check(stack):
        if stack.version == second.version:
            raise ValueError("Смоделированный отказ")
        return {"ready": True}

    monkeypatch.setattr("scripts.company.verify", check)
    assert deploy(first)["ready"]
    with pytest.raises(ValueError, match="восстановлен"):
        deploy(second)
    assert calls == [first.version, second.version, first.version]
    assert load(tmp_path, app.org) == first
    monkeypatch.setattr("scripts.company.verify", lambda stack: {"ready": True})
    deploy(second)
    assert load(tmp_path, app.org) == second
    rollback(tmp_path, app.org)
    assert load(tmp_path, app.org) == first
    assert load(tmp_path, app.org, file="previous.json") == second
    monkeypatch.setattr("scripts.company.resolve", lambda name: "changed")
    with pytest.raises(ValueError, match="изменился"):
        rollback(tmp_path, app.org)
    assert load(tmp_path, app.org) == first


def test_profile_subnets_reject_overlap_public_and_unusable_ranges(tmp_path):
    a = create(tmp_path, "lake", "На озере", 53880, subnet="10.123.17.0/28")
    assert a == read_profile(tmp_path, "lake")
    for subnet in (
        "10.123.17.0/24",
        "127.0.0.0/24",
        "192.0.2.0/27",
        "10.123.20.0/30",
        "192.168.3.8/28",
        "bad",
    ):
        with pytest.raises(ValueError):
            create(tmp_path, "hill", "Холм", 53881, subnet=subnet)
    create(tmp_path, "hill", "Холм", 53881, subnet="10.123.17.16/28")
