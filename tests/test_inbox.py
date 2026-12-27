from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from secrets import token_urlsafe
from zoneinfo import ZoneInfo

import httpx
import pytest

from spacefit.repository.reconciliation import registers
from tests.test_company import SETUP, request_from
from tests.test_visits import KEY, LEADS, SALES, request_body

pytestmark = pytest.mark.integration
SLOTS = LEADS + "/slots"
CHOICE = {"unitId": "a12", "layoutId": "l35"}


@pytest.fixture
def inbox(monkeypatch, request, mailbox):
    monkeypatch.setenv("SPACEFIT_CONTACT_KEY", token_urlsafe(34))
    client, db, settings = request.getfixturevalue("operator")
    profile = client.get(SETUP).json()
    assert profile["inboxReady"] and not client.get(LEADS + "/status").json()["enabled"]
    change = request_from(profile)
    change["profile"]["experience"]["brand"]["timeZone"] = "Asia/Yekaterinburg"
    change["profile"]["experience"]["booking"] = {
        "internal": True,
        "opens": 600,
        "closes": 720,
        "noticeMinutes": 60,
        "daysAhead": 7,
    }
    client.put(SETUP, json=change).raise_for_status()
    worker, body = request_body(client, db, settings)
    return client, db, settings, worker, body


def test_inbox_requires_contact_key_and_mail(operator):
    client, _, _ = operator
    profile = client.get(SETUP).json()
    assert not profile["inboxReady"]
    change = request_from(profile)
    change["profile"]["experience"]["booking"] = {"internal": True}
    assert client.put(SETUP, json=change).status_code == 422
    assert not client.get(LEADS + "/status").json()["enabled"]


def test_inbox_keeps_verified_contact_in_sales_without_crm(inbox):
    client, db, settings, worker, body = inbox
    availability = client.post(SLOTS, json=CHOICE).raise_for_status().json()
    assert availability["internal"] and availability["timeZone"] == "Asia/Yekaterinburg"
    assert 24 <= len(availability["times"]) <= 28
    slot = availability["times"][4]
    moment = datetime.fromisoformat(slot).astimezone(ZoneInfo(availability["timeZone"]))
    assert 10 <= moment.hour < 12
    body.update(appointmentAt=slot, settingsVersion=availability["version"])
    assert (
        client.post(LEADS, headers=KEY, json={**body, "email": "other@example.org"}).status_code
        == 403
    )
    assert client.post(LEADS, headers=KEY, json={**body, "consent": False}).status_code == 422
    assert client.post(LEADS, headers=KEY, json={**body, "settingsVersion": 0}).status_code == 409
    assert (
        client.post(
            LEADS, headers=KEY, json={**body, "appointmentAt": moment.replace(hour=13).isoformat()}
        ).status_code
        == 422
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda key: client.post(LEADS, headers={"Idempotency-Key": key}, json=body),
                ["one", "two"],
            )
        )
    assert sorted(result.status_code for result in results) == [201, 422]
    result = next(res for res in results if res.status_code == 201)
    lead = result.json()
    assert (
        client.post(
            LEADS, headers={"Idempotency-Key": result.request.headers["idempotency-key"]}, json=body
        ).json()
        == lead
    )
    assert lead["internal"] and lead["delivery"] == "complete"
    assert slot not in client.post(SLOTS, json=CHOICE).json()["times"]
    listing = client.get(SALES).raise_for_status().json()
    assert len(listing) == 1 and listing[0]["email"] == body["email"]
    assert listing[0]["attempts"] == 0 and listing[0]["crmId"] is None
    key = lead["id"]
    assert client.get(SALES + "/" + key + "/layout").json()["id"] == "l35"
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post("/api/v1/session").raise_for_status()
        assert guest.post(SLOTS, json=CHOICE).status_code == 404
        assert guest.get(SALES).status_code == 403
    decision = {"expected": 1, "stage": "confirmed", "minutes": 6}
    assert client.put(SALES + "/" + key, json=decision).json()["stage"] == "confirmed"
    assert client.post(LEADS + "/" + key + "/cancel?expected=2").json()["stage"] == "cancelled"
    assert slot in client.post(SLOTS, json=CHOICE).json()["times"]
    assert client.get(SALES + "/" + key + "/layout").status_code == 404
    assert client.delete("/api/v1/project").status_code == 202
    with db.transaction() as conn:
        assert conn.execute("SELECT id FROM jobs WHERE kind='crm'").fetchall() == []
        assert conn.execute("SELECT email FROM leads WHERE email IS NOT NULL").fetchall() == []
        assert (
            len(
                conn.execute(
                    "SELECT id FROM events WHERE type='lead.inbox' AND delivered_at IS NOT NULL"
                ).fetchall()
            )
            == 4
        )
    assert not worker.once(("crm",))
    register, issues = registers(settings.dsn, "north")
    assert not issues and not register.appointments


def test_closures_and_new_settings_invalidate_stale_form(inbox):
    client, _, _, _, body = inbox
    times = client.post(SLOTS, json=CHOICE).json()
    when = times["times"][5]
    day = datetime.fromisoformat(when).astimezone(ZoneInfo(times["timeZone"])).date()
    change = request_from(client.get(SETUP).json())
    for patch in (
        {"opens": 611},
        {"closes": 600},
        {"weekdays": []},
        {"weekdays": [2, 2]},
        {"daysAhead": 0},
        {"noticeMinutes": 9},
        {"internal": "yes"},
    ):
        experience = change["profile"]["experience"]
        original = experience["booking"]
        experience["booking"] = {**original, **patch}
        assert client.put(SETUP, json=change).status_code == 422
        experience["booking"] = original
    change["profile"]["experience"]["booking"]["closedDates"] = [day.isoformat()]
    client.put(SETUP, json=change).raise_for_status()
    assert when not in client.post(SLOTS, json=CHOICE).json()["times"]
    body.update(appointmentAt=when, settingsVersion=times["version"])
    assert client.post(LEADS, json=body, headers=KEY).status_code == 409
    body["settingsVersion"] += 1
    assert client.post(LEADS, json=body, headers=KEY).status_code == 422


def test_crm_and_inbox_are_mutually_exclusive(crm):
    client, _, _, _, _ = crm
    change = request_from(client.get(SETUP).json())
    change["profile"]["experience"]["booking"] = {"internal": True}
    assert client.put(SETUP, json=change).status_code == 422
    assert not client.get(LEADS + "/status").json()["internal"]


def test_sales_queue_searches_all_pages_and_hides_customer_data_from_guests(inbox):
    client, _, settings, _, body = inbox
    times = client.post(SLOTS, json=CHOICE).raise_for_status().json()
    path = SALES + "/query"
    for i, slot in enumerate(times["times"][:3]):
        body.update(appointmentAt=slot, settingsVersion=times["version"])
        client.post(
            LEADS, json=body, headers={"Idempotency-Key": "visit-" + str(i)}
        ).raise_for_status()

    def report(**filters):
        return client.post(path, json={"limit": 2, **filters}).raise_for_status().json()

    first = report()
    assert first["waiting"] == first["total"] == 3
    assert len(first["rows"]) == 2 and first["confirmed"] == first["failed"] == 0
    assert datetime.fromisoformat(first["rows"][0]["appointmentAt"]) == datetime.fromisoformat(
        times["times"][0]
    )
    assert "Берёзовый парк" in first["rows"][0]["building"]
    last = report(offset=2)
    assert len(last["rows"]) == 1
    identifier = last["rows"][0]["id"]
    assert report(query=identifier[:15].upper())["rows"] == last["rows"]
    assert report(query="Берёзовый")["total"] == 3
    assert report(query="%")["total"] == 0
    assert client.post(path, json={"limit": 101}).status_code == 422
    assert client.post(path, json={"stage": "unknown"}).status_code == 422
    assert client.post(path, json={"offset": -1}).status_code == 422
    client.put(
        SALES + "/" + identifier, json={"minutes": 4, "expected": 1, "stage": "confirmed"}
    ).raise_for_status()
    assert report(stage="waiting")["total"] == 2
    assert report(stage="confirmed")["rows"][0]["id"] == identifier
    assert not report(stage="failed")["total"]
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post("/api/v1/session").raise_for_status()
        assert guest.post(path, json={}).status_code == 403


def test_internal_booking_never_starts_crm_trial(inbox):
    from tests.test_widget import configure

    client, _, _, _, _ = inbox
    configure(client)
    response = client.post("/api/v1/admin/trials", json={"complexId": "birch", "confirmed": True})
    assert response.status_code == 503
    assert client.get("/api/v1/admin/trials").json()["trials"] == []


def test_open_trial_protects_delivery_mode(crm):
    from tests.test_widget import configure

    client, _, _, _, _ = crm
    configure(client)
    url = "/api/v1/admin/trials"
    campaign = (
        client.post(url, json={"complexId": "birch", "confirmed": True}).raise_for_status().json()
    )
    update = request_from(client.get(SETUP).json())
    update["profile"]["organization"]["channels"]["crm"] = None
    update["profile"]["experience"]["booking"]["internal"] = True
    assert client.put(SETUP, json=update).status_code == 422
    client.post(url + "/" + campaign["id"] + "/stop").raise_for_status()
    assert client.put(SETUP, json=update).status_code == 200
