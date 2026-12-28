import json
from hashlib import sha256

import pytest

from scripts import bundle
from scripts.build_inputs import revision
from scripts.company_stack import ROOT
from scripts.startup import Engine


def test_git_inputs_match_working_directory():
    from scripts.build_inputs import INPUTS

    tree = {
        p.relative_to(ROOT).as_posix(): p.read_bytes()
        for pattern in INPUTS
        for p in ROOT.glob(pattern)
    }
    expected = revision(tree)
    renamed = dict(tree)
    renamed["docs/domain.md"] = b"other"
    assert revision(renamed) == expected
    renamed["training/__init__.py"] = b"new"
    assert revision(renamed) != expected
    assert expected == revision()


@pytest.fixture
def kit(tmp_path, monkeypatch):
    data = tmp_path / "release.tar"
    data.write_bytes(b"checked fixture")
    arch = "arm64"
    monkeypatch.setattr(bundle, "engine", lambda: Engine(arch, "29.1.3", "5.0.1"))
    images: dict[str, dict[str, object]] = {}
    report = {
        "build": revision(),
        "commit": "a" * 40,
        "sha256": sha256(data.read_bytes()).hexdigest(),
        "images": images,
        "distinctLayers": 5,
    }
    for name in ("api", "web", "train", "ml"):
        images[name] = {
            "tag": f"spacefit-{name}:bundle-{report['build']}-{arch}",
            "architecture": arch,
            "configuration": sha256(name.encode()).hexdigest(),
            "identifiers": [
                sha256(name.encode()).hexdigest(),
                sha256((name + "-index").encode()).hexdigest(),
            ],
            "files": 40,
            "layers": 3,
            "python": {},
            "applicationFiles": 3,
        }
    manifest = tmp_path / "images.json"
    local: dict[str, str] = {}
    events = []
    monkeypatch.setattr(bundle, "resolve", lambda ref: local.get(ref, ""))

    def load(archive):
        assert archive.read() == data.read_bytes()
        events.append("load")
        for record in images.values():
            tag, identifiers = record["tag"], record["identifiers"]
            assert isinstance(tag, str) and isinstance(identifiers, list)
            local[tag] = "sha256:" + identifiers[-1]

    def tag(*parts, **opts):
        assert parts[:2] == ("image", "tag")
        assert parts[2] in local.values()
        local[parts[3]] = parts[2]
        events.append(parts[3])
        return ""

    monkeypatch.setattr(bundle, "load", load)
    monkeypatch.setattr(bundle, "execute", tag)

    def run(apply=False, digest=None):
        manifest.write_text(json.dumps(report))
        return bundle.install(
            data, manifest, digest or sha256(manifest.read_bytes()).hexdigest(), apply=apply
        )

    return data, report, local, events, run


def test_preview_install_and_repeat_never_replace_existing_image(kit):
    _, report, local, events, run = kit
    assert run()["loadRequired"] and not events
    assert run(True)["applied"]
    assert events == [
        "load",
        "spacefit-api:c-" + report["build"],
        "spacefit-web:c-" + report["build"],
    ]
    events.clear()
    assert not run(True)["loadRequired"] and not events
    local["spacefit-api:c-" + report["build"]] = "another"
    with pytest.raises(ValueError, match="занят"):
        run(True)
    assert not events


def test_supplied_digests_must_match_before_import(kit):
    data, _, _, events, run = kit
    with pytest.raises(ValueError, match="отчёта"):
        run(True, "0" * 64)
    data.write_bytes(b"changed")
    with pytest.raises(ValueError, match="архива"):
        run(True)
    assert not events


@pytest.mark.parametrize(
    "change", ["version", "arch", "tag", "missing", "duplicate", "config", "commit"]
)
def test_mixed_images_and_incomplete_release_do_not_touch_docker(kit, change):
    _, report, _, events, run = kit
    web = report["images"]["web"]
    if change == "version":
        report["build"] = "a" * 20
    if change == "arch":
        web["architecture"] = "amd64"
    if change == "tag":
        web["tag"] = "other:web"
    if change == "missing":
        del report["images"]["train"]
    if change == "duplicate":
        web["identifiers"].append(report["images"]["api"]["configuration"])
    if change == "config":
        web["configuration"] = "0" * 63
    if change == "commit":
        report["commit"] = "invalid"
    with pytest.raises(ValueError):
        run(True)
    assert not events


def test_verify_loaded_digest_before_creating_runtime_tags(kit, monkeypatch):
    _, _, _, events, run = kit
    monkeypatch.setattr(bundle, "load", lambda _: events.append("load"))
    with pytest.raises(ValueError, match="загруз"):
        run(True)
    assert events == ["load"]
