import os
from contextlib import closing
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageDraw

from spacefit.adapters.recognition import HttpExtractor
from spacefit.adapters.s3 import S3Store
from spacefit.config import Settings
from spacefit.domain.search import Scope
from spacefit.domain.vision import Crop
from spacefit.repository.db import Database, uid


def usage(db: Database, org: str) -> dict:
    with db.transaction() as conn:
        waiting = conn.execute(
            """SELECT DISTINCT r.version FROM recognitions r
            JOIN jobs j USING(org,project,id) WHERE r.org=%s AND j.state IN ('pending','running')
            ORDER BY r.version""",
            (org,),
        ).fetchall()
        policy = conn.execute(
            """SELECT phase,baseline,candidate,artifact FROM model_policy
            WHERE org=%s""",
            (org,),
        ).fetchone()
        known = conn.execute(
            "SELECT version,artifact FROM model_registry WHERE org=%s", (org,)
        ).fetchall()
        return {
            "pending": [row["version"] for row in waiting],
            "policy": policy,
            "known": {row["version"]: row["artifact"] for row in known},
        }


def drawing() -> bytes:
    frame = Image.new("L", (512, 384), 255)
    pen = ImageDraw.Draw(frame)
    for y in (35, 343):
        pen.line([(32, y), (480, y)], fill=0, width=11)
    for x in (37, 475):
        for start, end in ((32, 142), (232, 347)):
            pen.line([(x, start), (x, end)], fill=0, width=11)
    data = BytesIO()
    frame.save(data, "PNG")
    return data.getvalue()


def store_versions(db: Database, org: str, versions: dict[str, str]) -> None:
    with db.transaction() as conn:
        for version, digest in sorted(versions.items()):
            conn.execute(
                """INSERT INTO model_registry(org,version,artifact) VALUES(%s,%s,%s)
                ON CONFLICT(org,version) DO NOTHING""",
                (org, version, digest),
            )
            if not conn.execute(
                """SELECT 1 FROM model_registry
                WHERE org=%s AND version=%s AND artifact=%s""",
                (org, version, digest),
            ).fetchone():
                raise ValueError("Нельзя заменять уже зарегистрированную версию модели")


def check_models(settings: Settings, store: S3Store, scope: Scope) -> list[str]:
    versions: dict[str, str] = {}
    if not os.getenv("SPACEFIT_ML_URL"):
        raise ValueError("Сначала подключите основную модель")
    sample = drawing()
    digest = sha256(sample).hexdigest()
    name = "assets/" + uid()
    store.put(scope, name, sample, "image/png")
    try:
        for prefix in ("SPACEFIT_ML", "SPACEFIT_ML_CANDIDATE"):
            url = os.getenv(prefix + "_URL")
            if not url:
                continue
            version = os.environ[prefix + "_VERSION"]
            artifact = os.environ[prefix + "_SHA256"]
            if version in versions or artifact in versions.values():
                raise ValueError("Версии и сборки должны различаться")
            service = HttpExtractor(
                url,
                os.environ["SPACEFIT_ML_KEY"],
                version,
                settings.environment == "development",
                artifact,
            )
            result = service.extract(
                scope, store.read_url(scope, name, 90), 0, digest=digest, crop=Crop()
            )
            if result.method != "raster" or not result.lines:
                raise ValueError("Служба не вернула стены на контрольной схеме")
            versions[version] = artifact
    finally:
        store.delete(scope, name)
    with closing(Database(settings.dsn)) as db:
        store_versions(db, scope.org, versions)
    return list(versions)
