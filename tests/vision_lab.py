import json
import os
import socket
import time
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from threading import Thread

import uvicorn
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from recognition.http import make_app
from recognition.network import Weights
from spacefit.adapters.s3 import S3Store
from spacefit.domain.search import Scope
from spacefit.domain.vision import Crop
from training.corpus import Template, render


def drawing(project, trial):
    picture = render(Template(450, 340, 50, False, 2), "scan", 0, 99)
    image = Image.fromarray(picture.image)
    for index in range(512):
        metadata = PngInfo()
        metadata.add_text("Sequence", str(index))
        stream = BytesIO()
        image.save(stream, format="PNG", pnginfo=metadata, compress_level=1)
        content = stream.getvalue()
        hash_file = sha256(content).hexdigest()
        operation = sha256(
            f"north/{project}/{hash_file}/0/{Crop().model_dump_json()}".encode()
        ).hexdigest()
        if (int(operation[:12], 16) % 20 == 0) == trial:
            break
    else:
        raise AssertionError("Нет документа в группе")

    return content, operation


def clean(db, s3):
    root = Scope(org="north", project="catalog", actor="operator")
    with db.transaction() as conn:
        rows = conn.execute("SELECT org,project,id FROM assets").fetchall()
        layers = conn.execute(
            "SELECT project,id,layer_hash FROM recognitions WHERE layer_hash IS NOT NULL"
        ).fetchall()
    for row in rows:
        subject = root.model_copy(update={"project": row["project"]})
        s3.delete(subject, "assets/" + row["id"])
        for mode in ("full", "thumb"):
            s3.delete(subject, "previews/" + row["id"] + "/0-" + mode)
    for row in layers:
        s3.delete(
            root.model_copy(update={"project": row["project"]}),
            "layers/" + row["id"] + "/" + row["layer_hash"] + ".json",
        )


@contextmanager
def serve_model(path: Path, prefix: str, target: str):
    data = json.loads((path / "manifest.json").read_text())
    weights = Weights.load(path / "weights.npz", data["sha256"])
    app = make_app(weights, target, os.environ["SPACEFIT_ML_KEY"], True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        runner = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = Thread(target=runner.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 8
            while not runner.started and thread.is_alive() and time.monotonic() < until:
                time.sleep(0.01)
            if not runner.started:
                raise RuntimeError("Не удалось запустить распознавание")
            os.environ[prefix + "_URL"] = f"http://127.0.0.1:{sock.getsockname()[1]}"
            os.environ[prefix + "_VERSION"] = weights.version
            os.environ[prefix + "_SHA256"] = data["sha256"]
            yield
        finally:
            runner.should_exit = True
            thread.join(5)


@contextmanager
def models(db, config, *, recognition=True):
    if not config:
        yield
        return
    if not config["SPACEFIT_S3_BUCKET"].endswith("-test"):
        raise ValueError("Нужно отдельное тестовое хранилище")
    os.environ.update(config, SPACEFIT_ML_KEY=token_urlsafe(34))
    target = config["SPACEFIT_S3_ENDPOINT"] + "/" + config["SPACEFIT_S3_BUCKET"]
    store = S3Store(
        *(config["SPACEFIT_S3_" + key] for key in ("ENDPOINT", "BUCKET", "ACCESS", "SECRET"))
    )
    with ExitStack() as stack:
        if recognition:
            for directory, prefix in (("v1", "SPACEFIT_ML"), ("v2", "SPACEFIT_ML_CANDIDATE")):
                stack.enter_context(serve_model(Path(".local/models") / directory, prefix, target))
        try:
            yield
        finally:
            clean(db, store)
