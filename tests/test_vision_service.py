import json
import os
from hashlib import sha256
from secrets import token_urlsafe
from uuid import uuid4

import cv2 as cv
import httpx
import pytest

from recognition.http import make_app
from spacefit.adapters.recognition import HttpExtractor
from spacefit.domain.catalog import ReviewAction
from spacefit.domain.search import Scope
from spacefit.domain.vision import Crop
from spacefit.example import room_plan
from spacefit.repository.management import PgManagement
from spacefit.service.errors import BadInput, Forbidden, Missing, Unavailable
from spacefit.service.vision import select_lane
from spacefit.worker import Worker
from tests.contracts import TARGET
from training.corpus import Template, render
from training.documents import pdf_bytes

pytestmark = pytest.mark.integration


def link(monkeypatch, local_server, vision_model, s3):
    key = token_urlsafe(34)
    target = os.environ["SPACEFIT_S3_ENDPOINT"] + "/" + s3.bucket
    model = vision_model[2]
    monkeypatch.setenv("SPACEFIT_ML_VERSION", model.version)
    monkeypatch.setenv("SPACEFIT_ML_KEY", key)
    return local_server(make_app(model, target, key, True))


def test_signed_content_contract(monkeypatch, local_server, vision_model, s3, scope):
    data = pdf_bytes(render(Template(450, 340, 50, False, 1), "pdf", 0, 91))
    name = "assets/" + uuid4().hex
    s3.put(scope, name, data, "application/pdf")
    try:
        with link(monkeypatch, local_server, vision_model, s3) as url:
            gateway = HttpExtractor(
                url, os.environ["SPACEFIT_ML_KEY"], vision_model[2].version, True
            )
            address = s3.read_url(scope, name, 90)
            digest = sha256(data).hexdigest()
            result = gateway.extract(scope, address, 0, digest=digest, crop=Crop())
            assert result.method == "vector" and len(result.openings) == 3
            assert httpx.get(url + "/openapi.json").json() == json.loads(
                (TARGET / "recognition.json").read_text()
            )
            base_request = {
                "org": scope.org,
                "project": scope.project,
                "url": address,
                "page": 0,
                "digest": digest,
            }
            for auth in (None, "Basic invalid", "Bearer invalid"):
                rejected = httpx.post(
                    url + "/ml/v1/extract",
                    json=base_request,
                    headers={"Authorization": auth} if auth else {},
                )
                assert rejected.status_code == 401 and "X-Amz" not in rejected.text
            for other, location, expected in [
                (scope, address, "0" * 64),
                (scope, "https://example.invalid/a", digest),
                (scope.model_copy(update={"project": "elsewhere"}), address, digest),
            ]:
                with pytest.raises(BadInput):
                    gateway.extract(other, location, 0, digest=expected, crop=Crop())
            gateway.key = token_urlsafe(40)
            with pytest.raises(Unavailable):
                gateway.extract(scope, address, 0, digest=digest, crop=Crop())
            failed = httpx.post(url + "/ml/v1/extract", json={"url": address})
            assert failed.status_code == 422 and "X-Amz" not in failed.text
    finally:
        s3.delete(scope, name)


def process(client, worker, content):
    client.post("/api/v1/session").raise_for_status()
    asset = client.post("/api/v1/assets", content=content).raise_for_status().json()
    body = {"assetId": asset["id"], "page": 0}
    endpoint = "/api/v1/extractions"
    assert client.post(endpoint, json={**body, "page": 1}).status_code == 422
    identifier = client.post(endpoint, json=body).raise_for_status().json()["id"]
    assert client.post(endpoint, json=body).json()["id"] == identifier
    assert client.get(endpoint + "/" + identifier).status_code == 404
    assert worker.once(("extract",))
    return identifier


def test_full_review_and_withdrawal(request, monkeypatch, local_server, vision_model, s3):
    with link(monkeypatch, local_server, vision_model, s3) as url:
        monkeypatch.setenv("SPACEFIT_ML_URL", url)
        client, db, settings = request.getfixturevalue("live")
        worker = Worker(db, settings)
        content = cv.imencode(
            ".png", render(Template(450, 340, 50, False, 2), "scan", 0, 99).image
        )[1].tobytes()
        key = process(client, worker, content)
        endpoint = "/api/v1/extractions/" + key
        result = client.get(endpoint).raise_for_status().json()
        assert len(result["rooms"]) == 1 and result["method"] == "raster"
        choices = {
            label["id"]: {"lineId": label["lineIds"][0], "unit": label["unit"]}
            for label in result["labels"]
        }
        marks = [
            {"start": [68, 55], "end": [518, 55], "lengthMm": 4500},
            {"start": [68, 55], "end": [68, 395], "lengthMm": 3400},
        ]
        scale = endpoint + "/scale"
        assert client.post(scale, json={"marks": marks}).json()["status"] == "needs_measurement"
        control = {"marks": marks, "choices": choices}
        estimated = client.post(scale, json=control).raise_for_status().json()
        assert estimated["status"] == "ready" and estimated["divergence"] == 0
        assert estimated["toleranceMm"] >= 20
        plan = estimated["proposed"]
        plan["title"] = "Комната 17"
        review = {
            "predictionId": key,
            "measures": control,
            "plan": plan,
            "confirmed": True,
            "allowTraining": True,
        }
        url = "/api/v1/reviews"
        assert client.post(url, json=review).status_code == 403
        review["allowTraining"] = False
        assert (
            client.post(url, json={**review, "plan": {**plan, "toleranceMm": 0}}).status_code == 422
        )
        assert client.post(url, json={**review, "confirmed": False}).status_code == 422
        assert (
            client.post(url, json={**review, "measures": {"marks": marks[:1]}}).status_code == 422
        )
        with db.transaction() as conn:
            conn.execute(
                "UPDATE people SET email='reviewer@example.org',verified_at=now() WHERE id IN (SELECT actor FROM sessions)"
            )
        review["allowTraining"] = True
        saved = client.post(url, json=review).raise_for_status().json()["id"]
        assert client.post(url, json=review).status_code == 409
        source = "/api/v1/plans/" + saved
        assert client.get(source + "/source").json()["widthPx"] == 587
        with db.transaction() as conn:
            assert (
                conn.execute("SELECT state FROM annotation_reviews").fetchone()["state"]
                == "pending"
            )
        with db.transaction() as conn:
            for actor in ("annotator1", "annotator2"):
                conn.execute(
                    "INSERT INTO people(id,verified_at,email) VALUES(%s,now(),%s)",
                    (actor, actor + "@example.com"),
                )
                conn.execute(
                    "INSERT INTO org_roles(org,actor,role) VALUES('north',%s,'annotator')", (actor,)
                )
        reviews = PgManagement(db)
        first = Scope(org="north", project="catalog", actor="annotator1")
        second = first.model_copy(update={"actor": "annotator2"})
        example = reviews.annotations(first)[0]
        task = reviews.example(first, example.project, saved)
        assert task.measures.marks[0].length_mm == 4500
        record = reviews.annotation_source(first, example.project, saved)
        assert record.asset_id and record.page == 0
        fixed = task.plan.model_copy(update={"title": "Контрольный образец"})
        reviews.annotate(
            first,
            ReviewAction(
                project=example.project, plan_id=saved, action="annotated", geometry=fixed
            ),
        )
        approve = ReviewAction(project=example.project, plan_id=saved, action="approved")
        with pytest.raises(Forbidden):
            reviews.annotate(first, approve)
        assert reviews.example(second, example.project, saved).plan == fixed
        reviews.annotate(second, approve)
        assert not reviews.annotations(second)
        assert client.delete(source + "/training").status_code == 204
        with pytest.raises(Missing):
            reviews.annotation_source(first, example.project, saved)
        with db.transaction() as conn:
            assert (
                conn.execute("SELECT state FROM annotation_reviews").fetchone()["state"]
                == "withdrawn"
            )
        search = (
            client.post(
                "/api/v1/searches",
                headers={"Idempotency-Key": "sample"},
                json={
                    "catalogRevision": "north-42",
                    "planRevisions": [saved],
                    "furnitureRevision": "home-7",
                    "route": {"from": "entrance", "to": "balcony", "widthMm": 700},
                },
            )
            .raise_for_status()
            .json()
        )
        worker.once(("search",))
        result = client.get("/api/v1/searches/" + search["id"]).json()["results"][0]
        assert result["versions"]["extractor"] == vision_model[2].version
        assert result["status"] == "verified"
        assert client.delete("/api/v1/project").status_code == 202
        assert worker.once(("purge",))
        with db.transaction() as conn:
            assert conn.execute("SELECT count(*) n FROM recognitions").fetchone()["n"] == 0


def test_sf08_stop_service_manual_and_search(request, monkeypatch, local_server, vision_model, s3):
    with link(monkeypatch, local_server, vision_model, s3) as url:
        monkeypatch.setenv("SPACEFIT_ML_URL", url)
    client, db, settings = request.getfixturevalue("live")
    worker = Worker(db, settings)
    content = cv.imencode(".jpg", render(Template(450, 340, 50, False, 1), "scan", 0, 91).image)[
        1
    ].tobytes()
    job = process(client, worker, content)
    with db.transaction() as conn:
        conn.execute("UPDATE jobs SET ready_at=now() WHERE id=%s", (job,))
    assert worker.once(("extract",))
    assert client.get("/api/v1/jobs/" + job).json()["state"] == "failed"
    manual = room_plan(revision="own").model_dump(mode="json", by_alias=True)
    manual.update(checked=False, source="manual", reviewedBy=None)
    assert (
        client.post(
            "/api/v1/plans", json={"plan": {**manual, "rooms": []}, "confirmed": True}
        ).status_code
        == 422
    )
    assert client.post("/api/v1/plans", json={"plan": manual, "confirmed": True}).status_code == 201
    for private in ([], ["own"]):
        query = {
            "catalogRevision": "north-42",
            "furnitureRevision": "home-7",
            "planRevisions": private,
            "route": {"from": "entrance", "to": "balcony", "widthMm": 800},
        }
        result = client.post(
            "/api/v1/searches", headers={"Idempotency-Key": uuid4().hex}, json=query
        ).json()
        assert worker.once(("search",))
        found = client.get("/api/v1/searches/" + result["id"]).json()["results"][0]
        assert found["status"] == "verified" and found["clearanceMm"]["lowerBound"] == 900
    client.delete("/api/v1/project")
    worker.once(("purge",))


def test_candidate_lanes():
    config = {"phase": "canary", "baseline": "v1", "candidate": "v2"}
    assigned = [select_lane(config, "v1", "v2", f"{i:012x}")[0].lane for i in range(100)]
    assert assigned.count("canary") == 5
    main, shadow = select_lane({**config, "phase": "shadow"}, "v1", "v2", "0")
    assert main.version == "v1" and shadow == "v2"
    with pytest.raises(Unavailable):
        select_lane(config, "v1", "v3", "0")


def test_real_model_check_deletes_temporary_s3_object_after_good_and_failed_call(
    monkeypatch, local_server, vision_model, s3, db, scope, schema
):
    from spacefit.config import Settings
    from spacefit.model_check import check_models, usage

    settings = Settings(schema, "http://127.0.0.1:51880", scope.org)
    prefix = scope.org + "/" + scope.project + "/assets/"

    def objects():
        return s3.client.list_objects_v2(Bucket=s3.bucket, Prefix=prefix).get("Contents", [])

    initial = objects()
    with link(monkeypatch, local_server, vision_model, s3) as url:
        monkeypatch.setenv("SPACEFIT_ML_URL", url)
        monkeypatch.setenv("SPACEFIT_ML_SHA256", "0" * 64)
        with pytest.raises(Unavailable):
            check_models(settings, s3, scope)
        assert not usage(db, scope.org)["known"] and objects() == initial
        artifact = vision_model[1]["sha256"]
        monkeypatch.setenv("SPACEFIT_ML_SHA256", artifact)
        assert check_models(settings, s3, scope) == [vision_model[2].version]
        assert usage(db, scope.org)["known"] == {vision_model[2].version: artifact}
        assert objects() == initial
