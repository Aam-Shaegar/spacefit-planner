from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from spacefit.domain.search import Scope
from spacefit.repository.leads import PgLeads
from spacefit.repository.staff import grant
from spacefit.service.errors import Forbidden
from tests.test_company import SETUP, request_from
from tests.test_inbox import CHOICE, SLOTS
from tests.test_visits import LEADS, SALES

pytestmark = pytest.mark.integration


def capacity(client, limit):
    update = request_from(client.get(SETUP).json())
    update["profile"]["experience"]["booking"]["capacity"] = limit
    return client.put(SETUP, json=update)


def reserve(inbox, limit):
    client, _, _, _, body = inbox
    capacity(client, limit).raise_for_status()
    times = client.post(SLOTS, json=CHOICE).raise_for_status().json()
    when = times["times"][4]
    body.update(appointmentAt=when, settingsVersion=times["version"])
    return when, body


def send(client, body, unit):
    return client.post(
        LEADS, json={**body, "unitId": unit}, headers={"Idempotency-Key": "booking-" + unit}
    )


def test_limit_is_shared_across_different_units_and_cancellation_releases_it(inbox):
    client, _, _, _, _ = inbox
    for limit in [True, 0, -1, 101, "3"]:
        assert capacity(client, limit).status_code == 422
    when, body = reserve(inbox, 1)
    available = ["a12", "a24"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda unit: send(client, body, unit), available))
    assert sorted(response.status_code for response in results) == [201, 422]
    lead = next(result for result in results if result.status_code == 201).json()
    other = next(unit for unit in available if unit != lead["unitId"])
    again = send(client, body, lead["unitId"]).raise_for_status().json()
    assert again == lead

    def times():
        return (
            client.post(SLOTS, json={**CHOICE, "unitId": other}).raise_for_status().json()["times"]
        )

    assert when not in times()
    assert send(client, body, other).status_code == 422
    client.post(LEADS + "/" + lead["id"] + "/cancel?expected=1").raise_for_status()
    assert when in times()
    send(client, body, other).raise_for_status()


def test_assignment_has_independent_revision_and_preserves_delivery(inbox):
    client, db, settings, _, _ = inbox
    when, body = reserve(inbox, 2)
    first, second = [send(client, body, unit).raise_for_status().json() for unit in ("a12", "a24")]
    local = (
        datetime.fromisoformat(when).astimezone(ZoneInfo("Asia/Yekaterinburg")).date().isoformat()
    )

    def report(**filters):
        return client.post(SALES + "/query", json=filters).raise_for_status().json()

    assert report(day=local)["total"] == 2
    assert report(day="2001-02-03")["total"] == 0
    assert not report(assigned="mine")["total"]
    page = report(assigned="free")
    assert page["viewer"] == "operator" and page["total"] == 2
    assert page["team"] == [{"actor": "operator", "email": "operator@example.com"}]
    path = SALES + "/" + first["id"] + "/assignment"
    change = {"actor": "operator", "expected": 0, "revision": 1}
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post("/api/v1/session").raise_for_status()
        assert guest.put(path, json=change).status_code == 403
    assert client.put(path, json={**change, "actor": "unknown"}).status_code == 422
    row = client.put(path, json=change).raise_for_status().json()
    assert row["assignee"] == "operator" and row["assigneeEmail"] == "operator@example.com"
    assert row["assignment"] == 1 and row["revision"] == 1 and row["delivery"] == "complete"
    assert client.put(path, json=change).status_code == 409
    assert client.put(SALES + "/" + second["id"] + "/assignment", json=change).status_code == 422
    assert report(assigned="mine")["rows"] == [row]
    assert report(assigned="free")["total"] == 1
    assert all(
        "assignee" not in item and "assigneeEmail" not in item for item in client.get(LEADS).json()
    )
    assert client.put(path, json={**change, "actor": None, "expected": 1}).json()["assignment"] == 2
    assert report(assigned="free")["total"] == 2
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM lead_events").fetchone()["n"] == 2
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM audit WHERE action IN ('visit.assign','visit.release')"
            ).fetchone()["n"]
            == 2
        )


def test_manager_cannot_take_or_close_anothers_visit_and_access_revocation_releases_it(inbox):
    from spacefit.domain.visits import Assignment, Decision, SalesQuery

    client, db, _, _, _ = inbox
    _, body = reserve(inbox, 2)
    lead = send(client, body, "a12").raise_for_status().json()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO people(id,email,verified_at) VALUES ('helper','desk@example.org',now())"
        )
        conn.execute(
            "INSERT INTO project_access(org,project,actor,role) SELECT org,id,'helper','viewer' FROM projects WHERE org='north' AND kind='private' LIMIT 1"
        )
        grant(conn, "north", "desk@example.org", "sales")
    service = PgLeads(db)
    person = Scope(org="north", project="catalog", actor="helper")
    assert not service.query(person, SalesQuery()).team
    path = SALES + "/" + lead["id"] + "/assignment"
    change = {"actor": "operator", "expected": 0, "revision": 1}
    client.put(path, json=change).raise_for_status()
    for actor in ["helper", None]:
        with pytest.raises(Forbidden):
            service.assign(person, lead["id"], Assignment(actor=actor, expected=1, revision=1))
    with pytest.raises(Forbidden):
        service.decide(person, lead["id"], Decision(expected=1, stage="cancelled", minutes=3))
    client.put(path, json={**change, "actor": None, "expected": 1}).raise_for_status()
    row = service.assign(person, lead["id"], Assignment(actor="helper", expected=2, revision=1))
    assert row.assignee == "helper" and row.assignment == 3
    with db.transaction() as conn:
        grant(conn, "north", "desk@example.org", None)
    current = client.get(SALES).raise_for_status().json()[0]
    assert current["assignee"] is None and current["assignment"] == 4
    with pytest.raises(Forbidden):
        service.query(person, SalesQuery())
    client.post(LEADS + "/" + lead["id"] + "/cancel?expected=1").raise_for_status()
    assert client.put(path, json={**change, "revision": 2, "expected": 4}).status_code == 409


def test_parallel_assignment_never_allocates_one_manager_twice(inbox):
    client, _, _, _, _ = inbox
    _, body = reserve(inbox, None)
    leads = [send(client, body, unit).raise_for_status().json() for unit in ("a12", "a24")]

    def assign(row):
        return client.put(
            SALES + "/" + row["id"] + "/assignment",
            json={"actor": "operator", "expected": 0, "revision": 1},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(assign, leads))
    assert sorted(reply.status_code for reply in results) == [200, 422]
    assert client.post(SALES + "/query", json={"assigned": "mine"}).json()["total"] == 1
