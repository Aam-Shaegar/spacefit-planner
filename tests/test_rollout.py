import os
from secrets import token_urlsafe

import httpx
import pytest

from recognition.http import make_app
from recognition.network import Weights
from spacefit.domain.operations import QualityReview, Rollout, Runtime
from spacefit.domain.search import Scope
from spacefit.domain.vision import Assignment, ExtractRequest
from spacefit.repository.operations import PgOperations
from spacefit.repository.vision import PgVision
from spacefit.service.errors import BadInput, Conflict
from spacefit.service.vision import select_lane
from spacefit.worker import Worker
from tests.test_catalog import ADMIN, read, start
from tests.test_quality import batch, case, digest
from tests.vision_lab import clean, drawing
from training.train import train

pytestmark = pytest.mark.integration
MODELS = ADMIN + "/models"
REPORTS = ADMIN + "/evaluations"
EXTRACT = "/api/v1/extractions"
CATALOG = {"X-Project-Id": "catalog"}
OPERATOR = Scope(org="north", project="catalog", actor="operator")


@pytest.fixture(scope="session")
def candidate(tmp_path_factory):
    directory = tmp_path_factory.mktemp("training") / "candidate"
    report = train(directory, groups=48, version="check-2", initial=47)
    return Weights.load(directory / "weights.npz", report["sha256"])


@pytest.fixture
def models(monkeypatch, local_server, vision_model, candidate, s3, request):
    base = os.environ["SPACEFIT_S3_ENDPOINT"] + "/" + s3.bucket
    secret = token_urlsafe(34)
    monkeypatch.setenv("SPACEFIT_ML_KEY", secret)
    with (
        local_server(make_app(vision_model[2], base, secret, True)) as primary,
        local_server(make_app(candidate, base, secret, True)) as alternate,
    ):
        for prefix, url, weights in (
            ("SPACEFIT_ML", primary, vision_model[2]),
            ("SPACEFIT_ML_CANDIDATE", alternate, candidate),
        ):
            monkeypatch.setenv(prefix + "_URL", url)
            monkeypatch.setenv(prefix + "_VERSION", weights.version)
            monkeypatch.setenv(prefix + "_SHA256", weights.artifact)
        client, db, settings = request.getfixturevalue("operator")
        try:
            yield client, db, Worker(db, settings)
        finally:
            clean(db, s3)


def reviewer(db):
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO people(id,verified_at,email) VALUES('auditor',now(),'auditor@example.org')"
        )
        conn.execute("INSERT INTO org_roles(org,actor,role) VALUES('north','auditor','admin')")
    return OPERATOR.model_copy(update={"actor": "auditor"})


def test_quality_requires_independence_scope_and_matching_artifact(operator):
    client, db, settings = operator
    repo = PgOperations(db)
    user = reviewer(db)
    real = Runtime(development=False, baseline="v1", candidate="v2", artifact=digest("artifact"))
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post("/api/v1/session")
        assert guest.get(MODELS).status_code == 403
        assert guest.post(REPORTS, json=batch([case(0)]).model_dump()).status_code == 403
    for synthetic in (True, False):
        report = batch([case(i) for i in range(300)], version="v2", synthetic=synthetic)
        body = report.model_dump(mode="json", by_alias=True)
        record = client.post(REPORTS, json=body).raise_for_status().json()
        assert record["mine"] and record["metrics"][0]["passed"]
        assert record == client.post(REPORTS, json=body).json()
        approval = {"digest": record["digest"], "accept": True}
        assert client.post(REPORTS + "/review", json=approval).status_code == 403
        assert repo.review(user, QualityReview(**approval)).accepted
        assert repo.status(OPERATOR, real).qualified == (() if synthetic else ("scan",))
        assert not repo.status(
            OPERATOR, real.model_copy(update={"artifact": digest("different")})
        ).qualified
        changed = {**body, "protocol": digest("changed")}
        assert client.post(REPORTS, json=changed).status_code == 422
        with pytest.raises(Conflict):
            repo.review(user, QualityReview(digest=record["digest"], accept=False))
    assert len(client.get(MODELS).json()["evaluations"]) == 2


def test_emergency_stop_hides_listing_and_requeues_without_republishing(operator):
    client, db, settings = operator
    worker = Worker(db, settings)
    search = start(client)
    assert worker.once(("search",))
    layout = client.get(search).json()["results"][0]["layoutId"]
    command = {"planId": "p17-4", "expectedCatalog": "north-42"}
    endpoint = ADMIN + "/publications/stop"
    stopped = client.post(endpoint, json=command).raise_for_status().json()
    assert stopped["recalculations"] == 1
    assert client.post(endpoint, json=command).status_code == 409
    assert client.get("/api/v1/layouts/" + layout).json()["stale"]
    assert client.get(search).json()["replacementId"]
    assert worker.once(("search",))
    board = read(client)
    assert board["types"][0]["stopped"] and not board["types"][0]["publishedId"]
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) n FROM layouts WHERE NOT stale").fetchone()["n"] == 0


def draw(client, trial=False, headers=None, project="catalog"):
    content, operation = drawing(project, trial)
    asset = (
        client.post("/api/v1/assets", content=content, headers=headers).raise_for_status().json()
    )
    body = {"assetId": asset["id"], "page": 0, "source": "scan"}
    job = client.post(EXTRACT, json=body, headers=headers).raise_for_status().json()["id"]
    assert client.post(EXTRACT, json=body, headers=headers).json()["id"] == job
    return job, body, operation


def paired(client, db, worker):
    assert client.get(MODELS).json()["policy"]["phase"] == "primary"
    change = {"phase": "canary", "expected": 0, "sources": ["scan"]}
    assert client.put(MODELS, json=change).status_code == 422
    shadow = {"phase": "shadow", "expected": 0}
    assert client.put(MODELS, json=shadow).raise_for_status().json()["revision"] == 1
    assert client.put(MODELS, json=shadow).status_code == 409
    key, _, _ = draw(client, headers=CATALOG)
    assert worker.once(("extract",))
    assert client.get(EXTRACT + "/" + key, headers=CATALOG).json()["version"] == "check-1"
    change["expected"] = 1
    assert client.put(MODELS, json=change).status_code == 422
    assert worker.once(("extract",))
    with db.transaction() as conn:
        other = conn.execute("SELECT id FROM recognitions WHERE lane='shadow'").fetchone()["id"]
    assert client.get(EXTRACT + "/" + other, headers=CATALOG).status_code == 404
    status = client.get(MODELS).json()
    pair = status["pairs"][0]
    assert pair["pairs"] == 1 and not pair["failed"] and not pair["pending"]
    unsafe = {**status["runtime"], "development": False}
    with pytest.raises(BadInput):
        PgOperations(db).change(
            OPERATOR, Runtime.model_validate(unsafe), Rollout.model_validate(change)
        )
    assert client.put(MODELS, json={**change, "sources": ["pdf"]}).status_code == 422
    assert client.put(MODELS, json=change).raise_for_status().json()["revision"] == 2
    assert client.get(ADMIN + "/billing").json()["processed"] == 1
    return key


def save_review(client, key, headers, plan_id="revised", expected="p17-4"):
    endpoint = EXTRACT + "/" + key
    result = client.get(endpoint, headers=headers).raise_for_status().json()
    choices = {
        label["id"]: {"lineId": label["lineIds"][0], "unit": label["unit"]}
        for label in result["labels"]
    }
    controls = {
        "choices": choices,
        "marks": [
            {"start": [68, 55], "end": [518, 55], "lengthMm": 4500},
            {"start": [68, 55], "end": [68, 395], "lengthMm": 3400},
        ],
    }
    calibration = (
        client.post(endpoint + "/scale", json=controls, headers=headers).raise_for_status().json()
    )
    assert calibration["status"] == "ready", calibration["reasons"]
    proposal = calibration["proposed"]
    assert proposal
    review = {
        "predictionId": key,
        "measures": controls,
        "expected": expected,
        "plan": {**proposal, "id": plan_id, "typeId": "p17"},
        "confirmed": True,
    }
    client.post("/api/v1/reviews", json=review, headers=headers).raise_for_status()
    return review


def test_live_two_builds_controlled_release_rollback_archive_and_repeat(models):
    client, db, worker = models
    primary = paired(client, db, worker)
    job, body, operation = draw(client, True, CATALOG)
    assert worker.once(("extract",))
    assert client.get(EXTRACT + "/" + job, headers=CATALOG).json()["version"] == "check-2"
    review = save_review(client, job, CATALOG)
    publish = {
        "revision": "revised",
        "source": "synthetic",
        "expectedPublished": "p17-4",
        "publishAllowed": True,
        "displayAllowed": True,
        "measurementsChecked": True,
    }
    announced = client.post(ADMIN + "/publications", json=publish).raise_for_status().json()
    search = start(client, announced["revision"])
    assert worker.once(("search",))
    layout = client.get(search).json()["results"][0]["layoutId"]
    event = client.put(MODELS, json={"phase": "primary", "expected": 2}).raise_for_status().json()
    assert event["effects"] == {
        "withdrawn": 2,
        "stopped": 1,
        "rechecks": 1,
        "unpublished": 1,
        "recalculations": 1,
    }
    assert client.put(MODELS, json={"phase": "primary", "expected": 2}).status_code == 409
    assert client.get(EXTRACT + "/" + job, headers=CATALOG).status_code == 404
    assert client.get(EXTRACT + "/" + primary, headers=CATALOG).status_code == 200
    assert client.get("/api/v1/layouts/" + layout).json()["stale"]
    assert client.post("/api/v1/reviews", json=review, headers=CATALOG).status_code == 404
    assert client.post(ADMIN + "/publications", json=publish).status_code == 422
    with pytest.raises(Conflict):
        PgVision(db).start(
            OPERATOR,
            ExtractRequest.model_validate(body),
            Assignment(version="check-2", lane="canary"),
            None,
            operation,
            2,
        )
    assert worker.once(("extract",))
    metadata = client.get("/api/v1/plans/revised/source", headers=CATALOG).json()
    assert metadata["withdrawn"] and metadata["recheckState"] == "complete"
    newer = metadata["recheckId"]
    assert client.get(EXTRACT + "/" + newer, headers=CATALOG).json()["version"] == "check-1"
    assert client.get(ADMIN + "/billing").json()["processed"] == 2
    assert read(client)["types"][0]["publishedId"] is None
    save_review(client, newer, CATALOG, "after", "revised")
    assert (
        client.post(
            ADMIN + "/publications",
            json={**publish, "revision": "after", "expectedPublished": None},
        ).status_code
        == 201
    )
    assert read(client)["types"][0]["publishedId"] == "after"
    assert not worker.once(("extract",))
    policy = client.get(MODELS).json()["policy"]
    assert select_lane(policy, "check-1", "check-2", operation)[0].version == "check-1"


def test_failed_inference_reverts_automatically_and_recovers(models):
    client, db, worker = models
    paired(client, db, worker)
    key, _, _ = draw(client, True, CATALOG)
    worker.vision.models["check-2"].artifact = digest("unexpected")
    assert worker.once(("extract",))
    with db.transaction() as conn:
        conn.execute("UPDATE jobs SET ready_at=now() WHERE id=%s", (key,))
    assert worker.once(("extract",))
    report = client.get(MODELS).json()
    assert report["policy"]["phase"] == "primary" and report["events"][0]["reason"] == "inference"
    assert report["events"][0]["effects"]["rechecks"] == 1
    assert worker.once(("extract",))
    assert client.get(ADMIN + "/billing").json()["processed"] == 1
    assert client.get(ADMIN + "/billing").json()["reserved"] == 0
    assert not worker.once(("extract",))


def test_measured_unsafe_result_stops_private_plan_and_rejects_late_search(
    models, candidate, monkeypatch
):
    client, db, worker = models
    paired(client, db, worker)
    person = reviewer(db)
    project = client.post("/api/v1/session").raise_for_status().json()["projects"][0]["id"]
    job, _, _ = draw(client, True, project=project)
    assert worker.once(("extract",))
    save_review(client, job, {}, "home-scan", None)
    url = "/api/v1/searches"
    query = {
        "planRevisions": ["home-scan"],
        "catalogRevision": "north-42",
        "furnitureRevision": "home-7",
        "route": {"from": "entrance", "to": "balcony", "widthMm": 700},
    }
    key = (
        client.post(url, json=query, headers={"Idempotency-Key": "late"})
        .raise_for_status()
        .json()["id"]
    )
    flawed = batch([case(i, valid=i > 0) for i in range(300)], version="check-2", synthetic=False)
    report = flawed.model_copy(update={"artifact": candidate.artifact})
    record = (
        client.post(REPORTS, json=report.model_dump(mode="json", by_alias=True))
        .raise_for_status()
        .json()
    )
    assert not record["metrics"][0]["passed"]
    assert client.get(MODELS).json()["policy"]["phase"] == "canary"
    save = worker.search.repo.save_result

    def stop_then_save(*args, **kwargs):
        for _ in range(2):
            PgOperations(db).review(person, QualityReview(digest=record["digest"], accept=True))
        save(*args, **kwargs)

    monkeypatch.setattr(worker.search.repo, "save_result", stop_then_save)
    assert worker.once(("search",))
    status = client.get(MODELS).json()
    assert status["events"][0]["reason"] == "quality" and status["policy"]["revision"] == 3
    assert status["events"][0]["effects"]["stopped"] == 1
    assert client.get(url + "/" + key).json()["results"] == []
    assert client.post(url, json=query, headers={"Idempotency-Key": "blocked"}).status_code == 422
    assert worker.once(("extract",))
    assert client.get("/api/v1/plans/home-scan/source").json()["recheckState"] == "complete"
    with db.transaction() as conn:
        assert conn.execute("SELECT stale FROM layouts WHERE plan_id='home-scan'").fetchone()[
            "stale"
        ]
    assert client.delete("/api/v1/project").status_code == 202
    assert worker.once(("purge",))
    with db.transaction() as conn:
        assert not conn.execute("SELECT * FROM plan_stops WHERE project=%s", (project,)).fetchall()
        assert not conn.execute(
            "SELECT * FROM recognitions WHERE project=%s", (project,)
        ).fetchall()


def test_assignment_changes_container_without_moving_control_points(vision_model):
    from io import BytesIO

    import numpy as np
    from PIL import Image

    from recognition.predict import predict
    from spacefit.domain.vision import Measurements
    from spacefit.service.scale import ScaleCalibrator

    reference = None
    for project in ("room1", "room2", "catalog"):
        for trial in (False, True):
            content, operation = drawing(project, trial)
            assert (int(operation[:12], 16) % 20 == 0) == trial
            with Image.open(BytesIO(content)) as image:
                assert image.size == (587, 482)
                pixels = np.asarray(image)
            if reference is None:
                reference = pixels
            assert np.array_equal(reference, pixels)
    assert reference is not None
    result = predict(np.rot90(reference), vision_model[2])
    measurements = Measurements.model_validate(
        {
            "marks": [
                {"start": [68, 55], "end": [518, 55], "lengthMm": 4500},
                {"start": [68, 55], "end": [68, 395], "lengthMm": 3400},
            ]
        }
    )
    estimate = ScaleCalibrator().fit(measurements, result)
    assert estimate.status == "needs_measurement" and estimate.calibration is None
    assert "Точка за пределами выбранной области" in estimate.reasons
