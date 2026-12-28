import io
import json
import tarfile
from hashlib import sha256

import pytest

from scripts.images import (
    allowed,
    application_files,
    check_metadata,
    dependency,
    guard_name,
    image_ids,
    layer_content,
    validate_config,
    verify_build,
)


def layer(entries: list[tuple[str, bytes]]) -> io.BytesIO:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name, body in entries:
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            archive.addfile(entry, io.BytesIO(body))
    data.seek(0)
    return data


def test_no_crossing_between_image_sources():
    for component in ("api", "train", "ml"):
        assert allowed(component, "spacefit/domain/vision.py")
        assert allowed(component, "spacefit/runtime.py")
        assert not allowed(component, "tests/partner.py")
        assert allowed(component, "spacefit/repository/db.py") == (component == "api")
        assert allowed(component, "recognition/http.py") == (component != "api")
        assert allowed(component, "training/corpus.py") == (component == "train")
    assert not allowed("web", "spacefit/domain/vision.py")
    assert not allowed("ml", "spacefit/roles.py")


def test_layer_metadata_and_unexpected_files():
    raw = b"def calculate():\n    return 3\n"
    metadata = "app/.venv/lib/python3.12/site-packages/service-2.dist-info/METADATA"
    path = "app/spacefit/service/size.py"
    files, packages, count = layer_content(
        layer([(path, raw), (metadata, b"Name: Service\nVersion: 2\n")])
    )
    assert (
        files == {path: sha256(raw).hexdigest()} and packages == {("service", "2")} and count == 2
    )
    assert dependency("A_Sample.project") == "a-sample-project"
    with pytest.raises(ValueError):
        layer_content(layer([(path, raw), (path, raw)]))
    for blocked in (
        "app/.env",
        "app/model.npz",
        "release/.wh.index.html",
        "home/user/.ssh/config",
        "app/../x",
        "tmp/client.key",
    ):
        with pytest.raises(ValueError):
            layer_content(layer([(blocked, b"sample")]))
    sample = tarfile.TarInfo(
        "app/.venv/lib/python3.12/site-packages/numpy/lib/tests/data/py3-objarr.npy"
    )
    sample.size = 1024
    guard_name(sample)
    sample.size += 1
    with pytest.raises(ValueError):
        guard_name(sample)


def test_wrong_or_missing_client_bundle(tmp_path):
    with pytest.raises(ValueError):
        application_files("web", {}, tmp_path)
    for name in ("index.html", "third-party.txt", "mark.svg", "embed.js"):
        (tmp_path / name).write_bytes(b"demo")
    repo = {"web/public/mark.svg": b"demo", "web/public/embed.js": b"demo"}
    assert len(application_files("web", repo, tmp_path)) == 4
    with pytest.raises(ValueError):
        application_files("web", {**repo, "web/public/embed.js": b"changed"}, tmp_path)
    (tmp_path / "extra.js.map").write_bytes(b"source")
    with pytest.raises(ValueError):
        application_files("web", repo, tmp_path)


def test_unknown_metadata_and_unexpected_environment():
    options = {"User": "10001:10001", "Env": ["PATH=/app"]}
    validate_config({"config": options})
    for update in ({"User": "0"}, {"Env": ["SPACEFIT_DATABASE_URL=demo"]}):
        with pytest.raises(ValueError):
            validate_config({"config": {**options, **update}})
    for value in (
        {"comment": "unrelated"},
        {"architecture": "arm64", "config": {"value": "#share=" + "x" * 35}},
    ):
        data = layer([("blobs/sha256/example", json.dumps(value).encode())])
        with tarfile.open(fileobj=data) as archive, pytest.raises(ValueError):
            check_metadata(archive, set())


def test_classic_docker_references_must_match_last_layer():
    references = {"spacefit-api": {"lab": "a" * 64}}
    legacy = {"id": "b" * 64, "created": "1970-01-01T00:00:00Z", "os": "linux"}
    metadata = [
        ("repositories", json.dumps(references).encode()),
        ("blobs/sha256/example", json.dumps(legacy).encode()),
    ]
    with tarfile.open(fileobj=layer(metadata)) as archive:
        check_metadata(archive, set(), references)
        with pytest.raises(ValueError):
            check_metadata(archive, set(), {"spacefit-api": {"lab": "c" * 64}})
    with tarfile.open(fileobj=layer(metadata[1:])) as archive, pytest.raises(ValueError):
        check_metadata(archive, set())
    for update in ({"parent": "unknown"}, {"unknown": "value"}, {"id": "bad"}):
        metadata[1] = ("blobs/sha256/example", json.dumps(legacy | update).encode())
        with tarfile.open(fileobj=layer(metadata)) as archive, pytest.raises(ValueError):
            check_metadata(archive, set(), references)


@pytest.mark.parametrize("nested", [False, True])
def test_oci_index_connects_tag_configuration_and_layers(nested):
    root = "blobs/sha256/"
    configuration = "c" * 64
    payload = "a" * 64
    tag = "spacefit-api:lab"
    record = {"Config": root + configuration, "Layers": [root + payload], "RepoTags": [tag]}
    blobs = []

    def store(value):
        data = json.dumps(value).encode()
        code = sha256(data).hexdigest()
        blobs.append((root + code, data))
        return {"digest": "sha256:" + code, "size": len(data)}

    manifest = store(
        {
            "config": {"digest": "sha256:" + configuration},
            "layers": [{"digest": "sha256:" + payload}],
        }
    )
    foreign = {"digest": "sha256:" + "e" * 64, "platform": {"os": "unknown"}}
    main = store({"manifests": [manifest, foreign]}) if nested else manifest
    main["annotations"] = {"io.containerd.image.name": "docker.io/library/" + tag}
    data = json.dumps({"manifests": [main]}).encode()
    with tarfile.open(fileobj=layer([("index.json", data), *blobs])) as archive:
        assert set(image_ids(archive, record)) == {
            configuration,
            main["digest"][7:],
            manifest["digest"][7:],
        }
        for change in (
            {"Layers": [root + "b" * 64]},
            {"Config": root + "d" * 64},
            {"RepoTags": ["spacefit-web:lab"]},
            {"Layers": ["elsewhere/" + payload]},
        ):
            with pytest.raises(ValueError):
                image_ids(archive, record | change)


def test_delivery_tags_require_matching_build_labels_and_architecture():
    version = "a" * 20
    tag = "spacefit-web:bundle-" + version + "-arm64"
    config = {"config": {"Labels": {"io.spacefit.inputs": version}}, "architecture": "arm64"}
    verify_build(config, tag, version)
    verify_build({"config": {}}, "spacefit-api:lab", version)
    with pytest.raises(ValueError):
        verify_build(config, tag, "b" * 20)
    with pytest.raises(ValueError):
        verify_build(config, tag.replace("arm64", "amd64"), version)
    with pytest.raises(ValueError):
        verify_build({**config, "config": {}}, tag, version)
