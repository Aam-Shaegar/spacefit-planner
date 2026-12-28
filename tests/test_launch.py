from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from spacefit.repository.staff import grant, provision
from tests.test_catalog import publish

pytestmark = pytest.mark.integration
PATH = "/api/v1/admin/launch"
SESSION = "/api/v1/session"
SETUP = "/api/v1/admin/setup"


def load(client):
    return client.get(PATH).raise_for_status().json()


def choose(result, **changes):
    return {"expected": result["context"], "review": {**result["review"], **changes}}


def test_missing_people_guest_and_foreign_staff(operator):
    client, db, settings = operator
    initial = load(client)
    assert initial["context"]["version"] == 0 and initial["context"]["environment"] == "development"
    assert initial["updatedAt"] is None and not any(initial["review"].values())
    assert initial["canCheckStock"] and not initial["acceptsVisits"]
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post(SESSION).raise_for_status()
        assert guest.get(PATH).status_code == 403
        assert guest.put(PATH, json=choose(initial)).status_code == 403
        assert "review" not in guest.post(SESSION).json()
    provision(db, "second", "Другой офис")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO people(id,email,verified_at) VALUES('outside','outside@example.org',now())"
        )
        conn.execute("INSERT INTO org_roles VALUES ('second','outside','admin')")
    for changes in (
        {"operations": "outside"},
        {"support": "outside"},
        {"withdrawal": "outside"},
        {"support": "fixture"},
        {"visits": True},
        {"recovery": "true"},
        {"unknown": 1},
    ):
        assert client.put(PATH, json=choose(initial, **changes)).status_code == 422
    assert load(client) == initial


def test_same_version_cannot_replace_colleagues_review(operator):
    client, db, _ = operator
    initial = load(client)
    change = choose(
        initial,
        operations="operator",
        support="operator",
        withdrawal="operator",
        recovery=True,
        stock=True,
        disputes=True,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: client.put(PATH, json=change).status_code, range(2))) == [
            200,
            409,
        ]
    saved = load(client)
    assert saved["review"] == change["review"]
    assert saved["context"]["version"] == 1 and saved["updatedAt"]
    assert client.put(PATH, json=choose(saved)).json() == saved
    assert client.get(SETUP).json()["version"] == 0
    with db.transaction() as conn:
        assert conn.execute("SELECT org FROM launch_reviews").fetchall() == [{"org": "north"}]
    publish(client)
    changed = load(client)
    assert not changed["review"]["stock"] and changed["review"]["recovery"]
    assert client.put(PATH, json=choose(saved)).status_code == 409


def test_new_stock_stale_offers_and_environment_change(operator):
    client, db, _ = operator
    checked = (
        client.put(PATH, json=choose(load(client), stock=True, disputes=True))
        .raise_for_status()
        .json()
    )
    client.post(
        "/api/v1/admin/units",
        json=dict(
            complexId="trees",
            buildingId="t1",
            unitId="t01",
            typeId="green",
            complex="Сады",
            city="Казань",
            building="Север",
            price=3_500_000,
            rooms=1,
            floor=2,
            status="available",
        ),
    ).raise_for_status()
    current = load(client)
    assert current["context"]["stockVersion"] == 1
    assert current["review"]["disputes"] and not current["review"]["stock"]
    assert client.put(PATH, json=choose(checked)).status_code == 409
    with db.transaction() as conn:
        conn.execute("UPDATE units SET event_at=now()-interval '25 hours' WHERE id='a12'")
        conn.execute("UPDATE launch_reviews SET environment='staging' WHERE org='north'")
    stale = load(client)
    assert not stale["review"]["disputes"] and not stale["canCheckStock"]
    assert client.put(PATH, json=choose(stale, stock=True)).status_code == 422


def test_access_change_releases_duties_and_resets_checks(operator):
    client, db, _ = operator
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO people(id,email,verified_at) VALUES('helper','helper@example.org',now())"
        )
        conn.execute("INSERT INTO org_roles VALUES ('north','helper','sales')")
        conn.execute("INSERT INTO project_access VALUES ('north','catalog','helper','viewer')")
    initial = load(client)
    for field in ("operations", "withdrawal"):
        assert client.put(PATH, json=choose(initial, **{field: "helper"})).status_code == 422
    saved = (
        client.put(
            PATH, json=choose(initial, support="helper", disputes=True, operations="operator")
        )
        .raise_for_status()
        .json()
    )
    assert saved["review"]["support"] == "helper"
    with db.transaction() as conn:
        grant(conn, "north", "helper@example.org", None)
    current = load(client)
    assert current["review"]["operations"] == "operator"
    assert current["review"]["support"] is None
    assert not current["review"]["disputes"]
    assert client.put(PATH, json=choose(saved)).status_code == 409
    with db.transaction() as conn:
        conn.execute("INSERT INTO org_roles VALUES ('north','helper','sales')")
    assert load(client)["review"]["support"] is None


def test_settings_change_expires_visit_check(inbox, mailbox):
    client, *_ = inbox
    profile = client.get(SETUP).json()["profile"]
    current = load(client)
    assert current["acceptsVisits"]
    saved = (
        client.put(PATH, json=choose(current, visits=True, stock=True)).raise_for_status().json()
    )
    profile["experience"]["booking"]["opens"] = 60
    client.put(SETUP, json={"expectedVersion": 1, "profile": profile}).raise_for_status()
    refreshed = load(client)
    assert not refreshed["review"]["visits"] and refreshed["review"]["stock"]
    assert client.put(PATH, json=choose(saved)).status_code == 409
    assert not mailbox.messages
