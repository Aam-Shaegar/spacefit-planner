import io

import httpx
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from spacefit.adapters.inspector import ProcessInspector
from spacefit.adapters.s3 import S3Store
from spacefit.domain.search import Scope
from spacefit.domain.vision import Crop
from spacefit.repository.assets import PgAssets
from spacefit.service.assets import AssetService
from spacefit.service.errors import BadInput, Forbidden, Missing


def picture(fmt="PNG"):
    stream = io.BytesIO()
    Image.new("RGB", (820, 580), "white").save(stream, fmt)
    return stream.getvalue()


def pages(count):
    stream = io.BytesIO()
    canvas = Canvas(stream, pagesize=(400, 600))
    for n in range(count):
        canvas.drawString(40, 100, str(n))
        canvas.showPage()
    canvas.save()
    return stream.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_image_roundtrip(fmt):
    inspector = ProcessInspector()
    data = picture(fmt)
    assert inspector.inspect(data).mime == "image/" + fmt.lower()
    assert Image.open(io.BytesIO(inspector.preview(data, 0, True))).size == (240, 170)


def test_annotation_only_contains_selected_region():
    data = ProcessInspector().cropped(picture(), 0, Crop(left=0.25, right=0.75, rotation=90))
    assert Image.open(io.BytesIO(data)).size == (290, 820)


def test_pdf_and_limits():
    inspector = ProcessInspector()
    data = pages(80)
    assert len(inspector.inspect(data).pages) == 80
    assert Image.open(io.BytesIO(inspector.preview(data, 79, True))).size == (160, 240)
    for invalid in [pages(81), picture()[:40], b"%PDF-1.6", b"<html>", b"bad.jpg"]:
        with pytest.raises(BadInput):
            inspector.inspect(invalid)


def test_keys_and_lifetime(scope):
    for name in ("", "a/../b", "/a", "foo//b"):
        with pytest.raises(ValueError):
            S3Store.path(scope, name)


@pytest.mark.integration
def test_s3_signed_upload_and_purge(db, scope, s3):
    assets = PgAssets(db)
    service = AssetService(assets, s3, ProcessInspector())
    data = picture()
    other = Scope(org="other", project="same", actor="bob")
    viewer = Scope(org="north", project="same", actor="viewer")
    with pytest.raises(Forbidden):
        service.ingest(viewer, data)
    with pytest.raises(BadInput):
        service.ingest(scope, b"not a file")
    asset = service.ingest(scope, data)
    key = f"assets/{asset.id}"
    try:
        assert assets.lookup(scope, asset.id) == asset
        with pytest.raises(Missing):
            assets.lookup(other, asset.id)
        with pytest.raises(Missing):
            s3.read(other, key)
        with pytest.raises(ValueError):
            s3.read_url(scope, key, 301)
        url = s3.read_url(scope, key, 30)
        with httpx.Client(trust_env=False) as client:
            assert client.get(url.partition("?")[0]).status_code in {401, 403}
            signed = client.get(url)
            assert signed.status_code == 200
            assert signed.content == data
        preview = service.preview(viewer, asset.id, 0, True)
        assert preview == service.preview(scope, asset.id, 0, True)
        with pytest.raises(BadInput):
            service.preview(scope, asset.id, 1, False)
    finally:
        s3.delete(scope, key)
        s3.delete(scope, f"previews/{asset.id}/0-thumb")
    with pytest.raises(Missing):
        s3.read(scope, key)


@pytest.mark.integration
def test_deletion_clears_project_prefix_and_derived_images(db, scope, s3):
    from spacefit.repository.jobs import PgQueue
    from spacefit.repository.projects import PgProjects

    assert s3.bucket.endswith("-test")
    assets = PgAssets(db)
    service = AssetService(assets, s3, ProcessInspector())
    asset = service.ingest(scope, picture())
    service.preview(scope, asset.id, 0, False)
    item = PgProjects(db).delete(scope)
    with pytest.raises(Missing):
        assets.lookup(scope, asset.id)
    queue = PgQueue(db)
    job = queue.claim(("purge",))
    assert job is not None
    assert item == job.id
    s3.purge(job.scope)
    queue.complete(job)
    for key in (f"assets/{asset.id}", f"previews/{asset.id}/0-full"):
        with pytest.raises(Missing):
            s3.read(scope, key)


def test_still_running_extractors_use_two_positional_arguments():
    import json
    import subprocess
    import sys
    from pathlib import Path

    child = Path("spacefit/adapters/inspect_file.py").resolve()
    task = subprocess.run(
        [sys.executable, "-I", str(child), "-1", "0"],
        input=picture(),
        capture_output=True,
        timeout=12,
    )
    assert task.returncode == 0
    assert json.loads(task.stdout) == ["image/png", [[820, 580]]]
