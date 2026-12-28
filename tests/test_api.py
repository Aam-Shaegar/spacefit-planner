from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from spacefit.example import home, passage
from spacefit.worker import Worker

pytestmark = pytest.mark.integration


def query(revision="home-7", **values):
    return {
        "catalogRevision": "north-42",
        "furnitureRevision": revision,
        "route": passage().model_dump(by_alias=True),
        "preferences": [{"goal": "desks_near_window", "weight": 3}],
        **values,
    }


def start(client, key="trial", body=None):
    return client.post("/api/v1/searches", headers={"Idempotency-Key": key}, json=body or query())


def test_sf01_http_queue_result_and_reuse(live):
    client, db, settings = live
    assert client.get("/health/ready").json() == {"ready": True}
    assert start(client).status_code == 401
    info = client.post("/api/v1/session")
    assert info.status_code == 200
    assert "HttpOnly" in info.headers["set-cookie"]
    assert info.json()["projects"][0]["role"] == "owner"
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: start(client), range(2)))
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    endpoint = "/api/v1/searches/" + first.json()["id"]
    assert client.get(endpoint).json()["state"] == "pending"
    worker = Worker(db, settings)
    assert worker.once(("search",))
    assert not worker.once(("search",))
    status = client.get(endpoint).json()
    assert status["state"] == "complete", status
    assert status["checked"] == status["total"] == len(status["results"]) == 1
    assert status["query"]["route"] == query()["route"]
    assert status["query"]["preferences"] == query()["preferences"]
    card = status["results"][0]
    assert card["planRevision"] == "p17-4" and card["unitIds"] == ["a12", "a24"]
    assert card["clearanceMm"] == {"nominal": 950, "lowerBound": 900}
    assert card["status"] == "verified"
    path = "/api/v1/layouts/" + card["layoutId"]
    layout = client.get(path).json()
    assert layout["trajectory"][0][0] < 0 and layout["trajectory"][-1][0] > 4500
    assert {"extractor", "solver", "validator"} == set(layout["versions"])
    assert len(layout["positions"]) == 3
    with httpx.Client(base_url=settings.origin, trust_env=False) as foreign:
        foreign.post("/api/v1/session")
        assert foreign.get(endpoint).status_code == foreign.get(path).status_code == 404
    assert start(client, "repeat").status_code == 202
    assert worker.once(("search",))
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) n FROM layouts").fetchone()["n"] == 2
        assert (
            conn.execute("SELECT output FROM jobs ORDER BY created_at DESC LIMIT 1").fetchone()[
                "output"
            ]["cacheHits"]
            == 1
        )
    assert client.delete("/api/v1/session").status_code == 204
    assert client.get(path).status_code == 401


def test_conflict_validation_and_origins(live):
    client, _, _ = live
    assert (
        client.post("/api/v1/session", headers={"Origin": "https://other.invalid"}).status_code
        == 403
    )
    client.post("/api/v1/session")
    one = start(client).json()["id"]
    conflict = start(client, body=query(rooms=1))
    assert conflict.status_code == 409 and conflict.json()["current"] == one
    stale = start(client, "older", query(catalogRevision="north-41"))
    assert stale.status_code == 409 and stale.json()["current"] == "north-42"
    bad = start(client, "bad", query(route={"from": "a", "to": "b", "widthMm": 0}))
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "body.route.widthMm"
    assert client.post("/api/v1/searches", json=query()).status_code == 422
    assert start(client, "missing", query("missing")).status_code == 404
    assert client.get("/api/v1/layouts/foo", headers={"X-Project-Id": "bogus"}).status_code == 404


def test_sf02_api_version_and_lower_bound(live):
    client, db, settings = live
    client.post("/api/v1/session")
    pinned = home(True)
    edited = pinned.replace_item(pinned.items[0].model_copy(update={"depth_mm": 1100}), "home-8")
    response = client.post("/api/v1/furniture", json=edited.model_dump(by_alias=True))
    assert response.status_code == 201
    request = start(client, "deeper", query("home-8"))
    worker = Worker(db, settings)
    worker.once(("search",))
    status = client.get("/api/v1/searches/" + request.json()["id"]).json()
    result = status["results"][0]
    assert result["status"] == "needs_measurement"
    assert result["clearanceMm"] == {"nominal": 800, "lowerBound": 750}
    assert "снимите фиксацию" in result["violations"][0]["message"]
    with db.transaction() as conn:
        assert (
            conn.execute("SELECT body FROM furniture WHERE id='home-7'").fetchone()["body"][
                "items"
            ][0]["depthMm"]
            == 950
        )


def test_local_session_moves_from_previous_name_only_for_matching_project(live):
    client, _, settings = live
    initial = client.post("/api/v1/session").raise_for_status().json()
    name = "sf_session_" + str(client.base_url.port)
    assert name in client.cookies
    token = client.cookies[name]
    with httpx.Client(base_url=settings.origin, trust_env=False) as returning:
        result = returning.post(
            "/api/v1/session", headers={"Cookie": "sf_session=" + token}
        ).raise_for_status()
        assert result.json()["actor"] == initial["actor"]
        assert returning.cookies[name] == token
        assert any(
            line.startswith("sf_session=") and "Max-Age=0" in line
            for line in result.headers.get_list("set-cookie")
        )
        returning.delete("/api/v1/session").raise_for_status()
        new = returning.post(
            "/api/v1/session", headers={"Cookie": "sf_session=" + token}
        ).raise_for_status()
        assert new.json()["actor"] != initial["actor"]
        assert all(
            not line.startswith("sf_session=") for line in new.headers.get_list("set-cookie")
        )
