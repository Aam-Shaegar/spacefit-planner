from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

import httpx
import pytest

from tests.test_company import SETUP, request_from
from tests.test_inbox import CHOICE, SLOTS
from tests.test_visits import KEY, LEADS, SALES

pytestmark = pytest.mark.integration


def notifications(client, actor="operator", enabled=True):
    change = request_from(client.get(SETUP).json())
    change["profile"]["experience"]["brand"]["title"] = "Квартиры у озера"
    change["profile"]["experience"]["booking"].update(buyerUpdates=enabled, desk=actor)
    return client.put(SETUP, json=change)


def send(client, body, updates=True):
    slots = client.post(SLOTS, json=CHOICE).raise_for_status().json()
    assert "desk" not in slots
    assert slots["buyerUpdates"]
    body.update(appointmentAt=slots["times"][2], settingsVersion=slots["version"], updates=updates)
    result = client.post(LEADS, headers=KEY, json=body).raise_for_status().json()
    assert result["updates"] == updates
    assert client.post(LEADS, headers=KEY, json=body).json() == result
    assert client.post(LEADS, headers=KEY, json={**body, "updates": not updates}).status_code == 409
    return result["id"]


def decide(client, key, stage="confirmed", expected=1):
    return (
        client.put(SALES + "/" + key, json={"expected": expected, "stage": stage, "minutes": 2})
        .raise_for_status()
        .json()
    )


def wait_until(predicate):
    end = monotonic() + 9
    while not predicate() and monotonic() < end:
        sleep(0.06)
    assert predicate()


def test_mail_explicit_org_setting_then_buyer_permission_and_real_local_delivery(inbox, mailbox):
    client, db, settings, _, body = inbox
    times = client.post(SLOTS, json=CHOICE).json()
    assert not times["buyerUpdates"]
    body.update(appointmentAt=times["times"][2], settingsVersion=times["version"], updates=True)
    assert client.post(LEADS, json=body, headers=KEY).status_code == 422
    assert notifications(client, "wrong").status_code == 422
    notifications(client).raise_for_status()
    key = send(client, body)
    wait_until(lambda: client.get(SALES).json()[0]["deskNotice"] == "sent")
    assert len(mailbox.messages) == 1 and "Новая заявка" in mailbox.subjects[0]
    assert "Квартиры у озера" in mailbox.subjects[0] and "Asia/Yekaterinburg" in mailbox.messages[0]
    decide(client, key)
    wait_until(lambda: client.get(SALES).json()[0]["buyerNotice"] == "sent")
    assert len(mailbox.messages) == 2 and "Просмотр подтверждён" in mailbox.subjects[1]
    decide(client, key, expected=2)
    decide(client, key, "cancelled", 3)
    wait_until(lambda: client.get(SALES).json()[0]["buyerNotice"] == "sent")
    assert len(mailbox.messages) == 3 and "Просмотр отменён" in mailbox.subjects[2]
    for content in mailbox.messages:
        assert body["email"] not in content and "http" not in content and "l35" not in content
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) AS n FROM visit_notices").fetchone()["n"] == 3


def test_no_address_or_email_jobs_if_not_requested(inbox, mailbox):
    client, db, _, _, body = inbox
    notifications(client, None).raise_for_status()
    key = send(client, body, False)
    decide(client, key)
    with db.transaction() as conn:
        assert not conn.execute("SELECT * FROM visit_notices").fetchall()
    assert not mailbox.messages


def test_buyer_can_stop_updates_without_cancelling_booking(inbox, mailbox):
    client, db, settings, _, body = inbox
    notifications(client, None).raise_for_status()
    key = send(client, body)
    path = LEADS + "/" + key + "/notifications"
    with httpx.Client(base_url=settings.origin, trust_env=False) as other:
        other.post("/api/v1/session").raise_for_status()
        assert other.delete(path).status_code == 404
    for _ in range(2):
        result = client.delete(path).raise_for_status().json()
        assert not result["updates"] and result["stage"] == "requested"
    assert client.get(LEADS).json()[0]["updates"] is False
    decide(client, key)
    with db.transaction() as conn:
        assert not conn.execute("SELECT * FROM visit_notices").fetchall()
    assert not mailbox.messages


class ReceiptLog:
    def __init__(self):
        self.items = []
        self.unavailable = False

    def send(self, email, subject, body):
        from spacefit.service.errors import Unavailable

        if self.unavailable:
            raise Unavailable("Временная ошибка")
        self.items.append((email, subject, body))


@pytest.fixture
def controlled(inbox, monkeypatch):
    from spacefit.repository.notices import PgNotices
    from spacefit.service.notices import NoticeDelivery

    client, db, _, _, body = inbox
    log = ReceiptLog()
    repo = PgNotices(db)
    delivery = NoticeDelivery(repo, log)
    once = delivery.once
    monkeypatch.setattr(NoticeDelivery, "once", lambda self: False)
    notifications(client).raise_for_status()
    key = send(client, body)
    return client, db, key, log, repo, once


def make_due(db):
    with db.transaction() as conn:
        conn.execute("UPDATE visit_notices SET ready_at=now() WHERE state IN ('sending','pending')")


def test_two_processes_and_recovered_lease_cannot_acknowledge_another_attempt(controlled):
    client, db, key, log, repo, once = controlled
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: once(), range(2))) == [False, True]
    assert len(log.items) == 1
    decide(client, key)
    first = repo.take()
    assert first.email and first.email not in repr(first) and not repo.take()
    make_due(db)
    second = repo.take()
    assert second.id == first.id and second.lease != first.lease
    repo.finish(first, "sent")
    assert client.get(SALES).json()[0]["buyerNotice"] == "sending"
    repo.finish(second, "sent")
    assert client.get(SALES).json()[0]["buyerNotice"] == "sent" and not once()


def test_bounded_retries_and_explicit_redelivery_do_not_duplicate_the_visit(controlled):
    client, db, key, log, _, once = controlled
    log.unavailable = True
    for _ in range(3):
        assert once()
        assert not once()
        make_due(db)
    assert not once()
    path = SALES + "/" + key + "/retry"
    listing = client.post(SALES + "/query", json={"stage": "failed"}).raise_for_status().json()
    assert listing["failed"] == 1 and listing["rows"][0]["deskNotice"] == "failed"
    client.post(path).raise_for_status()
    assert client.post(path).status_code == 409
    log.unavailable = False
    assert once() and not once() and len(log.items) == 1
    assert client.post(path).status_code == 409
    listing = client.post(SALES + "/query", json={"stage": "failed"}).json()
    assert listing["failed"] == 0 and not listing["rows"]
    assert client.get(LEADS).json()[0]["revision"] == 1


@pytest.mark.parametrize(
    "reason", ["removed", "switched", "erased", "past", "stopped", "superseded"]
)
def test_verify_recipients_before_smtp_transfer(controlled, reason):
    client, db, key, log, _, once = controlled
    if reason == "removed":
        with db.transaction() as conn:
            conn.execute(
                "UPDATE org_roles SET role='editor' WHERE org='north' AND actor='operator'"
            )
    if reason == "switched":
        notifications(client, None, False).raise_for_status()
    if reason == "erased":
        decide(client, key)
        assert client.delete("/api/v1/project").status_code == 202
    if reason == "past":
        with db.transaction() as conn:
            conn.execute(
                "UPDATE leads SET appointment_at=now()-interval '1 hour' WHERE id=%s", (key,)
            )
    if reason == "stopped":
        decide(client, key)
        client.delete(LEADS + "/" + key + "/notifications").raise_for_status()
    if reason == "superseded":
        decide(client, key)
        decide(client, key, "cancelled", 2)
    while once():
        assert len(log.items) < 3
    if reason == "superseded":
        assert len(log.items) == 1 and "отменён" in log.items[0][1]
    else:
        assert not log.items
    with db.transaction() as conn:
        assert not conn.execute(
            "SELECT id FROM visit_notices WHERE state NOT IN ('sent','skipped')"
        ).fetchall()


def test_buyer_cancellation_informs_the_current_desk_and_opted_in_buyer(controlled):
    client, db, key, log, repo, once = controlled
    assert once()
    client.post(LEADS + "/" + key + "/cancel?expected=1").raise_for_status()
    assert once() and once() and not once()
    assert len(log.items) == 3
    assert any("Покупатель отменил" in item[1] for item in log.items)
    assert any("Просмотр отменён" in item[1] for item in log.items)


def test_openapi_booking_defaults_keep_notifications_disabled():
    from spacefit.domain.calendar import Booking
    from spacefit.domain.company import Experience

    raw = Experience.model_json_schema()["properties"]["booking"]["default"]
    assert "desk" not in raw and "buyerUpdates" not in raw
    assert Booking.model_validate(raw) == Booking() and not Booking().buyer_updates


def test_suspension_waits_for_outbound_notifications_even_after_cancellation(controlled):
    from tests.test_handoff import REQUESTS, STOP

    client, db, key, log, repo, once = controlled
    decide(client, key, "cancelled")
    info = client.get(REQUESTS).raise_for_status().json()["activity"]
    assert info["meetings"] == 0 and info["deliveries"] > 0
    assert client.post(REQUESTS, json=STOP).status_code == 422
    while once():
        assert len(log.items) <= 1
    assert client.get(REQUESTS).json()["activity"]["deliveries"] == 0
    client.post(REQUESTS, json=STOP).raise_for_status()
