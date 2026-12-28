from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest

from spacefit.domain.widget import allocate
from spacefit.example import passage
from spacefit.worker import Worker

ADMIN = "/api/v1/admin"
WIDGET = "/api/v1/widget"
PARENT = "https://partner.example.com"


def configure(client, sites=None):
    data = client.get(ADMIN).raise_for_status().json()["organization"]
    profile = {**data, "domains": [PARENT] if sites is None else sites}
    client.put(ADMIN + "/organization", json=profile).raise_for_status()


def entry(**kwargs):
    return {
        "org": "north",
        "complexId": "birch",
        "parent": PARENT,
        "visitor": str(uuid4()),
        **kwargs,
    }


def test_quota_has_no_overflow_and_exact_allocation():
    assert allocate(8199, 8200, 8200, lambda n: 0) == "standard"
    assert allocate(8200, 8199, 8200, lambda n: 0) == "widget"
    assert allocate(8200, 8200, 8200, lambda n: 0) is None
    assert allocate(0, 0, 8200, lambda n: n - 1) == "widget"


@pytest.mark.integration
def test_embed_cookie_csp_scope_and_revocation(request, monkeypatch, tmp_path):
    (tmp_path / "index.html").write_text("<html lang=ru></html>")
    monkeypatch.setenv("SPACEFIT_WEB", str(tmp_path))
    staff, db, settings = request.getfixturevalue("operator")
    configure(staff)
    with httpx.Client(base_url=settings.origin, trust_env=False) as client:
        for host in (PARENT + ".bad.org", "https://evil.example.com", PARENT + "; object-src *"):
            assert client.get("/embed/north/birch", params={"parent": host}).status_code == 403
        good = client.get("/embed/north/birch", params={"parent": PARENT}).raise_for_status()
        assert "frame-ancestors " + PARENT + ";" in good.headers["Content-Security-Policy"]
        assert "frame-ancestors 'none'" in client.get("/").headers["Content-Security-Policy"]
        assert client.post(WIDGET, json=entry(complexId="wrong")).status_code == 403
        assert client.post(WIDGET, json=entry(org="other")).status_code == 403
        result = client.post(WIDGET, json=entry()).raise_for_status()
        assert not result.cookies and result.json()["session"]["variant"] == "widget"
        assert client.get("/api/v1/workspace").status_code == 401
        client.headers["Authorization"] = "Widget " + result.json()["token"]
        for path in ("assets", "plans", "admin", "extractions", "projects"):
            assert (
                client.get("/api/v1/admin").status_code == 403
                if path == "admin"
                else client.post("/api/v1/" + path, json={}).status_code == 403
            )
        query = {
            "catalogRevision": "north-42",
            "furnitureRevision": "home-7",
            "route": passage().model_dump(by_alias=True),
        }
        path = "/api/v1/searches"
        for more in ({"complexId": "river"}, {"planRevisions": ["private"]}):
            assert (
                client.post(
                    path, headers={"Idempotency-Key": "denied"}, json={**query, **more}
                ).status_code
                == 403
            )
        key = (
            client.post(path, headers={"Idempotency-Key": "allowed"}, json=query)
            .raise_for_status()
            .json()["id"]
        )
        assert Worker(db, settings).once(("search",))
        response = client.get(path + "/" + key).json()
        assert response["query"]["complexId"] == "birch"
        card = response["results"][0]
        assert card["unitIds"] == ["a12", "a24"]
        choice = {"layoutId": card["layoutId"], "unitId": "a12"}
        assert client.post("/api/v1/choices", json=choice).status_code == 204
        assert (
            client.post("/api/v1/choices", json={**choice, "layoutId": "foreign"}).status_code
            == 404
        )
        configure(staff, [])
        assert client.get("/api/v1/workspace").status_code == 401
        assert client.post(WIDGET, json=entry()).status_code == 403


@pytest.mark.integration
def test_widget_storage_follows_its_complex_and_observation_window(request, monkeypatch, tmp_path):
    (tmp_path / "index.html").write_text("<html><head></head><body></body></html>")
    monkeypatch.setenv("SPACEFIT_WEB", str(tmp_path))
    staff, db, _, _, _ = request.getfixturevalue("crm")
    configure(staff)

    def verify(mode, complex_id="birch"):
        page = staff.get("/embed/north/" + complex_id, params={"parent": PARENT}).raise_for_status()
        assert page.headers["cache-control"] == "no-store"
        assert page.text.count('<meta name="spacefit-pilot" content="' + mode + '">') == 1

    def begin():
        return (
            staff.post(ADMIN + "/trials", json={"complexId": "birch", "confirmed": True})
            .raise_for_status()
            .json()["id"]
        )

    def end(trial):
        staff.post(ADMIN + "/trials/" + trial + "/stop").raise_for_status()

    verify("off")
    assert "spacefit-pilot" not in staff.get("/").text
    trial = begin()
    verify("enroll")
    verify("off", "river")
    end(trial)
    verify("off")
    trial = begin()
    for _ in range(2):
        staff.post(WIDGET, json=entry()).raise_for_status()
    with db.transaction() as conn:
        conn.execute("UPDATE trials SET target_per_arm=1 WHERE org='north' AND id=%s", (trial,))
    verify("resume")
    end(trial)
    verify("resume")
    with db.transaction() as conn:
        conn.execute(
            "UPDATE participants SET assigned_at=now()-interval '31 days' WHERE org='north' AND trial=%s",
            (trial,),
        )
    verify("off")
    begin()
    verify("enroll")


@pytest.mark.integration
def test_trial_sticks_and_control_does_not_run_geometry(crm):
    staff, db, settings, _, _ = crm
    configure(staff)
    start = ADMIN + "/trials"
    campaign = {"complexId": "birch", "confirmed": True}
    assert staff.post(start, json={**campaign, "confirmed": False}).status_code == 422
    trial = staff.post(start, json=campaign).raise_for_status().json()["id"]
    assert staff.post(start, json=campaign).status_code == 409
    visitor = entry()
    with httpx.Client(base_url=settings.origin, trust_env=False) as client:
        with ThreadPoolExecutor(max_workers=5) as pool:
            visits = list(
                pool.map(
                    lambda _: client.post(WIDGET, json=visitor).raise_for_status().json(), range(5)
                )
            )
        assert len({v["session"]["variant"] for v in visits}) == 1
        assert len({v["token"] for v in visits}) == 5
        assert all("participant" not in v["session"] for v in visits)
        assert (
            client.post(WIDGET, json=entry(visitor=None)).json()["session"]["variant"] == "widget"
        )
        data = staff.get(start).json()["trials"][0]
        assert data["widget"] + data["standard"] == 1
        assert data["targetPerArm"] == 8200 and data["windowDays"] == 30
        assert data["baseline"] == 0.05 and data["uplift"] == 0.01
        with db.transaction() as conn:
            conn.execute(
                "UPDATE participants SET variant='standard' WHERE org='north' AND trial=%s",
                (trial,),
            )
        client.headers["Authorization"] = "Widget " + visits[0]["token"]
        units = client.get(WIDGET + "/units").raise_for_status().json()
        assert [u["id"] for u in units] == ["a12", "a24"]
        assert client.post("/api/v1/choices", json={"unitId": "a12"}).status_code == 204
        assert client.post("/api/v1/searches", json={}).status_code == 403
        assert staff.post(start + "/" + trial + "/stop").status_code == 204
        assert staff.get(start).json()["trials"][0]["stoppedAt"]
        assert staff.post(start, json=campaign).status_code == 422
        assert client.post(WIDGET, json=visitor).json()["session"]["variant"] == "standard"


@pytest.mark.integration
def test_trial_without_crm_does_not_accept_visitors(operator):
    staff, _, _ = operator
    configure(staff)
    assert (
        staff.post(ADMIN + "/trials", json={"complexId": "birch", "confirmed": True}).status_code
        == 503
    )


@pytest.mark.integration
def test_effect_uses_crm_once_per_visitor_with_full_window(crm):
    staff, db, _, _, _ = crm
    configure(staff)
    url = ADMIN + "/trials"
    trial = (
        staff.post(url, json={"complexId": "birch", "confirmed": True})
        .raise_for_status()
        .json()["id"]
    )
    url += "/" + trial
    assert (
        staff.put(url + "/costs", json={"expense": 820000, "benchmark": 12000}).status_code == 204
    )
    assert staff.get(url + "/analysis").raise_for_status().json()["difference"] is None
    with db.transaction() as conn:
        conn.execute("ALTER TABLE participants SET (autovacuum_enabled=false)")
        conn.execute("ALTER TABLE leads SET (autovacuum_enabled=false)")
        conn.execute(
            """INSERT INTO participants(org,trial,id,visitor_hash,variant,assigned_at)
            SELECT 'north',%s,arm||i,arm||i,arm,now()-interval '31 days'
            FROM (VALUES ('widget'),('standard')) a(arm) CROSS JOIN generate_series(1,8200) i""",
            (trial,),
        )
        conn.execute(
            """INSERT INTO leads(org,project,actor,id,request_key,request_hash,participant,unit_id,plan_id,channel,consent_version,
            created_at,appointment_at,stage,minutes,complaint,crm_visit_at)
            SELECT org,'catalog','operator',id,id,'d',id,'a12','p17-4','sales',1,assigned_at+interval '1 hour',assigned_at+interval '1 day',
            CASE WHEN id='widget2' THEN 'cancelled' ELSE 'visited' END,3,id='standard1',
            CASE WHEN id='widget2' THEN NULL ELSE assigned_at+interval '1 day' END
            FROM participants WHERE trial=%s AND
            regexp_replace(id,'[a-z]','','g')::int<=CASE WHEN variant='widget' THEN 493 ELSE 410 END""",
            (trial,),
        )
        conn.execute(
            """INSERT INTO leads(org,project,actor,id,request_key,request_hash,participant,unit_id,plan_id,channel,consent_version,
            created_at,appointment_at,stage,minutes,crm_visit_at)
            SELECT org,'catalog','operator',id||'e',id||'e','d',id,'a24','p17-4','sales',1,assigned_at,assigned_at+interval '2 days',
            'visited',2,CASE WHEN id='widget1' THEN assigned_at+interval '2 days'
              WHEN id='standard500' THEN assigned_at+interval '30 days' END
            FROM participants WHERE trial=%s AND id IN ('widget1','standard500','widget500')""",
            (trial,),
        )
        conn.execute("UPDATE participants SET assigned_at=now() WHERE id='widget8200'")
    response = staff.get(url + "/analysis", timeout=5).raise_for_status()
    assert response.elapsed.total_seconds() < 5
    report = response.json()
    assert report["difference"] is None and report["widget"]["observed"] == 8199
    with db.transaction() as conn:
        conn.execute(
            "UPDATE participants SET assigned_at=now()-interval '31 days' WHERE id='widget8200'"
        )
    report = staff.get(url + "/analysis").raise_for_status().json()
    assert report["standard"] == {
        "observed": 8200,
        "attended": 410,
        "cancelled": 0,
        "complaints": 1,
        "minutes": 1232,
    }
    assert report["widget"] == {
        "observed": 8200,
        "attended": 492,
        "cancelled": 1,
        "complaints": 0,
        "minutes": 1483,
    }
    diff = report["difference"]
    assert diff["change"] == pytest.approx(0.01)
    assert 0 < diff["lower"] < 0.01 < diff["upper"] < 0.02
    assert diff["incrementalCost"] == 10000 and diff["cheaper"] is True
    with db.transaction() as conn:
        conn.execute("UPDATE leads SET crm_visit_at=NULL WHERE participant LIKE 'widget%%'")
    assert staff.get(url + "/analysis").json()["difference"]["incrementalCost"] is None
