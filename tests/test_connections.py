import json
from pathlib import Path
from secrets import token_urlsafe

import pytest

from scripts.company import load, replace
from scripts.connections import activate_changes, prepare, show, undo
from scripts.install_config import Customer, create, read_profile, write_private
from tests.test_installer import customer


def proposal(org="lake"):
    def service(name):
        return dict(
            id=name,
            url=f"https://{name}.example.org",
            key=token_urlsafe(34),
            webhook=token_urlsafe(34),
        )

    return dict(
        org=org,
        crm=[service("office")],
        stock=[dict(source="erp", actor="catalog-user", key=token_urlsafe(34))],
        payments=[
            dict(
                **service("billing"),
                checkoutOrigin="https://pay.example.org",
                offer=dict(sku="basic", quantity=5, amount=12000, currency="RUB"),
            )
        ],
    )


@pytest.fixture
def stack(tmp_path):
    home = tmp_path / "profiles"
    app = create(
        home,
        "lake",
        "На озере",
        53772,
        mode="staging",
        customer=Customer.model_validate(customer()),
    )
    write_private(
        home / app.org / "running.json", {"version": "5" * 20, "images": {"service": "correct"}}
    )
    return load(home, app.org)


def switcher(monkeypatch, fail=False):
    versions = []

    def switch(target):
        versions.append(target.app.access)
        if fail and target.app.access != "access":
            raise ValueError("Отказ при проверке")
        return {"ready": True, "requires": {"crm": [], "payments": []}}

    monkeypatch.setattr(
        "scripts.company_stack.Stack.commission",
        lambda _stack, _service: {"requires": {"crm": [], "payments": []}},
    )
    monkeypatch.setattr("scripts.company.resolve", lambda tag: "correct")
    monkeypatch.setattr("scripts.connections.refresh", switch)
    return versions


def test_new_connectors_are_validated_without_showing_keys_and_apply_as_one_version(
    stack, tmp_path, monkeypatch
):
    draft = proposal()
    path = tmp_path / "add.json"
    write_private(path, draft)
    switch = switcher(monkeypatch)
    batch = prepare(stack, path)
    assert show(stack) == {"crm": [], "payments": [], "stock": []}
    assert batch.summary() == {"crm": ["office"], "payments": ["billing"], "stock": ["erp"]}
    assert "https://" not in repr(batch) and draft["crm"][0]["key"] not in repr(batch)
    assert not switch
    result = activate_changes(stack, batch)
    assert result["ready"]
    live = load(stack.root.parent, stack.app.org)
    assert live.app.access != stack.app.access and switch == [live.app.access]
    assert show(live) == batch.summary()
    root = Path(live.parameters()["SF_SECRETS"])
    assert root.stat().st_mode & 0o077 == 0
    before = json.loads((stack.root / "access" / "api.json").read_text())
    api = json.loads((root / "api.json").read_text())
    worker = json.loads((root / "worker.json").read_text())
    assert all(api[k] == v for k, v in before.items())
    assert api["SPACEFIT_CRM_PROFILES"] == worker["SPACEFIT_CRM_PROFILES"]
    assert "SPACEFIT_PAYMENT_PROFILES" not in worker and "SPACEFIT_STOCK_FEEDS" not in worker
    assert "SPACEFIT_ENROLLMENT_KEY" not in worker
    assert "SPACEFIT_SMTP_PASSWORD" not in worker
    assert all(mode.stat().st_mode & 0o222 == 0 for mode in root.iterdir())
    assert not prepare(live, path).changed
    undo(live)
    assert read_profile(stack.root.parent, "lake").access == "access"
    assert switch == [live.app.access, "access"]


def test_failure_rolls_back_both_services_and_secret_pointer(stack, tmp_path, monkeypatch):
    path = tmp_path / "add.json"
    write_private(path, proposal())
    versions = switcher(monkeypatch, fail=True)
    with pytest.raises(ValueError, match="восстановлен"):
        activate_changes(stack, prepare(stack, path))
    assert len(versions) == 2 and versions[-1] == "access"
    assert read_profile(stack.root.parent, "lake") == stack.app
    assert not list(stack.root.glob("access-*"))
    assert not (stack.root / "switch.json").exists()


def test_refuse_demo_foreign_or_invalid_keys_and_ambiguous_routes(stack, tmp_path, monkeypatch):
    home = stack.root.parent
    create(home, "demo", "Демо", 53512)
    path = tmp_path / "add.json"
    draft = proposal("demo")
    write_private(path, draft)
    versions = switcher(monkeypatch)
    with pytest.raises(ValueError):
        prepare(load(home, "demo"), path)
    with pytest.raises(ValueError):
        prepare(stack, path)
    for problem in (
        "plain",
        "reuse",
        "actor",
        "duplicate",
        "fields",
        "origin",
        "unexpected",
        "empty",
        "own",
    ):
        draft = proposal()
        entry = draft["crm"][0]
        if problem == "plain":
            entry["url"] = "http://office.example.org"
        if problem == "reuse":
            draft["stock"][0]["key"] = entry["webhook"]
        if problem == "actor":
            draft["stock"][0]["actor"] = ""
        if problem == "duplicate":
            draft["crm"] *= 2
        if problem == "fields":
            entry["org"] = "other"
        if problem == "origin":
            draft["payments"][0]["checkoutOrigin"] = "http://localhost"
        if problem == "unexpected":
            draft["provider"] = "other"
        if problem == "empty":
            draft = {"org": "lake"}
        if problem == "own":
            entry["key"] = json.loads((stack.root / "access" / "api.json").read_text())[
                "SPACEFIT_CONTACT_KEY"
            ]
        replace(path, draft)
        with pytest.raises(ValueError) as failure:
            prepare(stack, path)
        assert entry["webhook"] not in str(failure.value)
    replace(path, proposal())
    path.chmod(0o644)
    with pytest.raises(ValueError):
        prepare(stack, path)
    assert not versions


def test_rotation_needs_explicit_intent_and_preserves_existing_profiles(
    stack, tmp_path, monkeypatch
):
    one = proposal()
    path = tmp_path / "add.json"
    write_private(path, one)
    switcher(monkeypatch)
    activate_changes(stack, prepare(stack, path))
    live = load(stack.root.parent, "lake")
    update = {"org": "lake", "crm": proposal()["crm"]}
    replace(path, update)
    with pytest.raises(ValueError):
        prepare(live, path)
    rotate = prepare(live, path, rotate=True)
    assert rotate.changed and show(live) == rotate.summary()
    update["crm"][0]["url"] = "https://other.example.org"
    replace(path, update)
    with pytest.raises(ValueError):
        prepare(live, path, rotate=True)
    with pytest.raises(ValueError):
        activate_changes(stack, prepare(stack, path))


def test_interrupted_switch_recovers_selected_configuration_before_another_change(
    stack, monkeypatch
):
    from scripts.connections import recover_switch

    marker = stack.root / "switch.json"
    write_private(
        marker, {"project": stack.app.project, "old": "access", "new": "access-" + "8" * 20}
    )
    versions = switcher(monkeypatch)
    recover_switch(stack)
    assert versions == ["access"] and not marker.exists()
    recover_switch(stack)
    assert versions == ["access"]
    write_private(marker, {"project": "other", "old": "access", "new": "access-" + "8" * 20})
    with pytest.raises(ValueError):
        recover_switch(stack)
    assert marker.exists() and versions == ["access"]


def test_preview_is_read_only_and_cli_never_prints_partner_credentials(
    stack, tmp_path, monkeypatch, capsys
):
    import sys

    from scripts.company import main

    sample = proposal()
    path = tmp_path / "connections.json"
    write_private(path, sample)
    versions = switcher(monkeypatch)
    cmd = ["company", "--home", str(stack.root.parent), "connections", "lake", "--file", str(path)]
    monkeypatch.setattr(sys, "argv", cmd)
    main()
    assert not versions and read_profile(stack.root.parent, "lake").access == "access"
    monkeypatch.setattr(sys, "argv", cmd + ["--apply"])
    main()
    main()
    assert len(versions) == 1
    text = capsys.readouterr().out
    assert "Предварительная" in text and "Изменений нет" in text
    assert "billing" in text and "office" in text and "erp" in text
    assert "https://" not in text and "catalog-user" not in text
    for name in ("crm", "stock", "payments"):
        entry = sample[name][0]
        assert entry["key"] not in text and ("webhook" not in entry or entry["webhook"] not in text)


def test_same_slug_in_another_installation_cannot_receive_an_existing_proposal(
    stack, tmp_path, monkeypatch
):
    home = tmp_path / "other"
    create(
        home, "lake", "У озера", 53122, mode="staging", customer=Customer.model_validate(customer())
    )
    write_private(
        home / "lake" / "running.json", {"version": "5" * 20, "images": {"service": "correct"}}
    )
    target = load(home, "lake")
    versions = switcher(monkeypatch)
    path = tmp_path / "add.json"
    write_private(path, proposal())
    with pytest.raises(ValueError):
        activate_changes(target, prepare(stack, path))
    assert not versions and read_profile(home, "lake").access == "access"


@pytest.mark.parametrize(
    "required", [{"crm": ["office"], "payments": []}, {"crm": [], "payments": ["billing"]}, None]
)
def test_prevent_reverting_profiles_still_in_use_or_running_an_old_api(
    stack, tmp_path, monkeypatch, required
):
    path = tmp_path / "add.json"
    write_private(path, proposal())
    versions = switcher(monkeypatch)
    activate_changes(stack, prepare(stack, path))
    live = load(stack.root.parent, "lake")
    monkeypatch.setattr(
        "scripts.company_stack.Stack.commission",
        lambda _stack, _service: {"requires": required} if required else {},
    )
    with pytest.raises(ValueError, match="профил|обновите"):
        undo(live)
    assert versions == [live.app.access] and read_profile(stack.root.parent, "lake") == live.app
    assert not (stack.root / "switch.json").exists()


def test_restore_current_configuration_if_booking_became_active_during_undo(
    stack, tmp_path, monkeypatch
):
    path = tmp_path / "add.json"
    write_private(path, proposal())
    versions = switcher(monkeypatch)
    activate_changes(stack, prepare(stack, path))
    live = load(stack.root.parent, "lake")

    def changed(target):
        versions.append(target.app.access)
        return {"requires": {"crm": ["office"], "payments": []}}

    monkeypatch.setattr("scripts.connections.refresh", changed)
    with pytest.raises(ValueError, match="восстановлена"):
        undo(live)
    assert (
        versions == [live.app.access, "access", live.app.access]
        and read_profile(stack.root.parent, "lake") == live.app
    )
    assert not (stack.root / "switch.json").exists()
