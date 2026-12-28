import json
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe

import pytest

from scripts.company import load
from scripts.connections import activate_changes, prepare, undo
from scripts.install_config import Customer, create, write_private
from tests.test_connections import proposal
from tests.test_installer import customer


def model(name):
    return {
        "version": "sf-vision-" + name,
        "url": "https://" + name + ".example.org",
        "sha256": sha256(name.encode()).hexdigest(),
    }


def registration():
    return {
        "org": "lake",
        "primary": model("spring"),
        "candidate": model("autumn"),
        "key": token_urlsafe(34),
    }


@pytest.fixture
def site(tmp_path, monkeypatch):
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
    state = {
        "requires": {"crm": [], "payments": []},
        "modelUse": {"pending": [], "policy": None, "known": {}},
    }
    monkeypatch.setattr("scripts.company_stack.Stack.commission", lambda _stack, _service: state)
    monkeypatch.setattr("scripts.company.resolve", lambda tag: "correct")
    monkeypatch.setattr("scripts.connections.refresh", lambda stack: state)
    return load(home, app.org), state


def test_image_service_key_never_reaches_browser_api_or_compose(site, tmp_path):
    from scripts.model_routes import prepare_models, report

    stack, state = site
    config = registration()
    path = tmp_path / "models.json"
    write_private(path, config)
    batch = prepare_models(stack, path)
    assert batch.changed and config["key"] not in repr(batch)
    disabled = report(stack)
    assert disabled == {"primary": None, "candidate": None}
    assert "extract" not in stack.parameters()["SF_WORK_KINDS"]
    activate_changes(stack, batch)
    live = load(stack.root.parent, stack.app.org)
    params = live.parameters()
    assert params["SF_ML_URL"] == config["primary"]["url"]
    assert params["SF_CANDIDATE_SHA256"] == config["candidate"]["sha256"]
    assert "extract" in params["SF_WORK_KINDS"]
    current = report(live)
    assert current == {"primary": "sf-vision-spring", "candidate": "sf-vision-autumn"}
    key = config["key"]
    folder = Path(params["SF_SECRETS"])
    assert key not in str(params) + str(report(live))
    assert key not in (folder / "api.json").read_text()
    assert json.loads((folder / "worker.json").read_bytes())["SPACEFIT_ML_KEY"] == key
    assert not prepare_models(live, path).changed
    crm = tmp_path / "integration.json"
    write_private(crm, proposal())
    activate_changes(live, prepare(live, crm))
    updated = load(stack.root.parent, stack.app.org)
    assert report(updated) == current
    state["modelUse"]["pending"] = [config["primary"]["version"]]
    with pytest.raises(ValueError):
        activate_changes(updated, prepare_models(updated, None))
    state["modelUse"]["pending"] = []
    activate_changes(updated, prepare_models(updated, None))
    off = load(stack.root.parent, stack.app.org)
    assert report(off) == disabled
    undo(off)
    assert report(load(stack.root.parent, stack.app.org)) == current


@pytest.mark.parametrize(
    "reason",
    [
        "http",
        "secret",
        "org",
        "host",
        "same_version",
        "same_hash",
        "extra",
        "missing",
        "malformed",
        "empty",
    ],
)
def test_refuse_unusable_or_foreign_models_without_echoing_content(site, tmp_path, reason):
    from scripts.model_routes import prepare_models

    stack, _ = site
    raw = registration()
    if reason == "http":
        raw["primary"]["url"] = "http://ml.example.org"
    if reason == "secret":
        raw["key"] = "short"
    if reason == "org":
        raw["org"] = "another"
    if reason == "host":
        raw["candidate"]["url"] = raw["primary"]["url"]
    if reason == "same_version":
        raw["candidate"]["version"] = raw["primary"]["version"]
    if reason == "same_hash":
        raw["candidate"]["sha256"] = raw["primary"]["sha256"]
    if reason == "extra":
        raw["untrusted"] = True
    if reason == "missing":
        raw.pop("primary")
    if reason == "malformed":
        raw["candidate"]["sha256"] = "invalid"
    if reason == "empty":
        raw["primary"]["version"] = ""
    path = tmp_path / "models.json"
    write_private(path, raw)
    with pytest.raises(ValueError) as failure:
        prepare_models(stack, path)
    assert raw["key"] not in str(failure.value)
    assert stack.app.access == "access"


def test_accepted_artifacts_and_active_shadow_are_required_across_switch(site, tmp_path):
    from scripts.model_routes import prepare_models

    stack, state = site
    config = registration()
    path = tmp_path / "models.json"
    write_private(path, config)
    activate_changes(stack, prepare_models(stack, path))
    live = load(stack.root.parent, stack.app.org)
    primary = config["primary"]["version"]
    state["modelUse"]["known"] = {primary: config["primary"]["sha256"]}
    state["modelUse"]["policy"] = {
        "phase": "shadow",
        "baseline": primary,
        "candidate": config["candidate"]["version"],
        "artifact": config["candidate"]["sha256"],
    }
    with pytest.raises(ValueError):
        undo(live)
    path = tmp_path / "rotate.json"
    write_private(path, {**config, "key": token_urlsafe(34)})
    with pytest.raises(ValueError):
        prepare_models(live, path)
    activate_changes(live, prepare_models(live, path, rotate=True))
    live = load(stack.root.parent, stack.app.org)
    state["modelUse"]["policy"] = None
    forged = tmp_path / "revise.json"
    write_private(
        forged, {**config, "primary": {**config["primary"], "sha256": sha256(b"new").hexdigest()}}
    )
    with pytest.raises(ValueError):
        activate_changes(live, prepare_models(live, forged, rotate=True))


def test_endpoint_change_requires_replacing_shared_secret(site, tmp_path):
    from scripts.model_routes import prepare_models

    stack, _ = site
    config = registration()
    path = tmp_path / "one.json"
    write_private(path, config)
    activate_changes(stack, prepare_models(stack, path))
    live = load(stack.root.parent, stack.app.org)
    switched = tmp_path / "two.json"
    write_private(
        switched, {**config, "primary": {**config["primary"], "url": "https://second.example.org"}}
    )
    with pytest.raises(ValueError):
        prepare_models(live, switched, rotate=True)


def test_model_registry_is_isolated_and_rolls_back_mixed_update(db):
    from spacefit.model_check import store_versions, usage

    primary = {"spring": sha256(b"first").hexdigest()}
    altered = {"spring": sha256(b"second").hexdigest(), "autumn": sha256(b"next").hexdigest()}
    store_versions(db, "north", primary)
    store_versions(db, "north", primary)
    store_versions(db, "other", altered)
    with pytest.raises(ValueError):
        store_versions(db, "north", altered)
    assert usage(db, "north") == {"pending": [], "known": primary, "policy": None}
    assert usage(db, "other")["known"] == altered


def test_cli_checks_model_document_without_installing_or_printing_credentials(site, tmp_path):
    import subprocess
    import sys

    stack, _ = site
    config = registration()
    path = tmp_path / "model-profile.json"
    write_private(path, config)
    command = [
        sys.executable,
        "-m",
        "scripts.company",
        "--home",
        str(stack.root.parent),
        "models",
        stack.app.org,
    ]
    dry = subprocess.run([*command, "--file", str(path)], capture_output=True, check=True)
    assert b"sf-vision-spring" in dry.stdout
    assert config["key"].encode() not in dry.stdout + dry.stderr
    assert b"https" not in dry.stdout
    state = subprocess.run(command, capture_output=True, check=True)
    assert json.loads(state.stdout) == {"primary": None, "candidate": None}
    unsafe = tmp_path / "incorrect.json"
    write_private(unsafe, {**config, "org": "other"})
    refused = subprocess.run([*command, "--file", str(unsafe), "--apply"], capture_output=True)
    assert refused.returncode == 1 and not refused.stdout
    assert config["key"].encode() not in refused.stderr and b"Traceback" not in refused.stderr


def test_invalid_candidate_leaves_services_and_profile_unchanged(site, tmp_path, monkeypatch):
    from scripts.model_routes import prepare_models, report

    stack, state = site
    path = tmp_path / "active.json"
    write_private(path, registration())

    def preview(_stack, action):
        if action == "models":
            raise ValueError("Нет ответа")
        return state

    monkeypatch.setattr("scripts.company_stack.Stack.commission", preview)
    before = set(stack.root.iterdir())
    with pytest.raises(ValueError, match="Нет ответа"):
        activate_changes(stack, prepare_models(stack, path))
    assert set(stack.root.iterdir()) == before
    assert report(stack)["primary"] is None
