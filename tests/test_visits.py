import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from spacefit.example import passage
from spacefit.worker import Worker
from tests.partner import hook

pytestmark = pytest.mark.integration
SALES = "/api/v1/sales"
LEADS = "/api/v1/leads"
CONTACTS = "/api/v1/contacts"
KEY = {"Idempotency-Key": "booking"}
MAIL = "operator@example.com"


def request_body(client, db, settings, stale=False):
    if stale:
        with db.transaction() as conn:
            conn.execute("UPDATE units SET event_at=now()-interval '25 hours'")
    query = {
        "catalogRevision": "north-42",
        "furnitureRevision": "home-7",
        "route": passage().model_dump(by_alias=True),
    }
    client.post("/api/v1/searches", headers=KEY, json=query).raise_for_status()
    worker = Worker(db, settings)
    assert worker.once(("search",))
    with db.transaction() as conn:
        assert conn.execute("UPDATE layouts SET id='l35' RETURNING id").fetchone()
    slot = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    return worker, {
        "unitId": "a12",
        "layoutId": "l35",
        "email": MAIL,
        "appointmentAt": slot.isoformat(),
        "consentVersion": 1,
        "consent": True,
    }


def due(db):
    with db.transaction() as conn:
        conn.execute("UPDATE jobs SET ready_at=now() WHERE kind='crm' AND state='pending'")


def test_sf09_lost_acceptance_one_meeting_and_ack(crm):
    client, db, settings, stand, _ = crm
    worker, body = request_body(client, db, settings)
    assert client.post(LEADS, headers=KEY, json={**body, "consent": False}).status_code == 422
    assert (
        client.post(LEADS, headers=KEY, json={**body, "email": "other@example.com"}).status_code
        == 403
    )
    assert client.post(LEADS, headers=KEY, json={**body, "layoutId": "wrong"}).status_code == 404
    assert client.get(SALES).json() == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, retry = list(
            pool.map(
                lambda _: client.post(LEADS, headers=KEY, json=body).raise_for_status().json(),
                range(2),
            )
        )
    assert first == retry and first["stage"] == "requested"
    assert client.post(LEADS, headers=KEY, json={**body, "unitId": "a24"}).status_code == 409
    assert client.post(LEADS, headers={"Idempotency-Key": "other"}, json=body).status_code == 422
    identifier = first["id"]
    stand.connection_lost = True
    assert worker.once(("crm",))
    assert len(stand.leads) == 1 and len(stand.calls) == 1
    assert client.get(SALES).json()[0]["delivery"] == "pending"
    with db.transaction() as conn:
        entry = conn.execute(
            "SELECT payload,delivered_at FROM events WHERE type='lead.upsert'"
        ).fetchone()
        assert not entry["delivered_at"] and "email" not in entry["payload"]
    due(db)
    assert worker.once(("crm",))
    assert not worker.once(("crm",))
    assert len(stand.leads) == len(stand.receipts) == 1 and len(stand.calls) == 2
    assert stand.calls[0] == stand.calls[1]
    packet = stand.leads[identifier]
    assert packet["unitId"] == "a12" and packet["email"] == MAIL and packet["layoutId"] == "l35"
    assert "project" not in packet and "plan" not in packet
    board = client.get(SALES).raise_for_status().json()[0]
    assert board["attempts"] == 2 and board["delivery"] == "complete" and board["deliveredAt"]
    assert board["crmId"] == "visit-" + identifier
    path = SALES + "/" + identifier + "/layout"
    assert client.get(path).json()["id"] == "l35"
    with httpx.Client(base_url=settings.origin, trust_env=False) as reader:
        ticket = {"token": packet["layoutUrl"].split("=")[-1]}
        sample = reader.post("/api/v1/shared", json=ticket).raise_for_status().json()
        assert [u["id"] for u in sample["units"]] == ["a12"] and sample["id"] == "l35"
        reader.post("/api/v1/session")
        assert reader.get(path).status_code == 403
        assert client.delete("/api/v1/project").status_code == 202
        assert reader.post("/api/v1/shared", json=ticket).status_code == 404
        assert client.get(path).status_code == 404
        assert not client.get(SALES).json()
        assert worker.once(("crm",))
        assert stand.leads[identifier]["withdrawn"]
        assert set(stand.leads[identifier]) == {
            "version",
            "leadId",
            "revision",
            "stage",
            "withdrawn",
            "occurredAt",
            "eventId",
        }
        assert stand.leads[identifier]["stage"] == "cancelled"


def test_stale_unit_must_be_confirmed_and_crm_outcomes_replayed(crm):
    client, db, settings, stand, _ = crm
    worker, body = request_body(client, db, settings, True)
    result = client.post(LEADS, headers=KEY, json=body).raise_for_status().json()
    assert result["stage"] == "confirm_stock"
    identifier = result["id"]
    url = SALES + "/" + identifier
    assert worker.once(("crm",))
    decision = {"expected": 1, "stage": "confirmed", "minutes": 4}
    assert client.put(url, json=decision).status_code == 422
    decision["stockConfirmed"] = True
    assert client.put(url, json=decision).raise_for_status().json()["stage"] == "confirmed"
    assert client.put(url, json=decision).status_code == 409
    assert worker.once(("crm",))
    action = {"expected": 2, "stage": "visited", "minutes": 16, "complaint": True}
    assert client.put(url, json=action).status_code == 422
    with db.transaction() as conn:
        conn.execute("UPDATE leads SET appointment_at=now()-interval '1 minute'")
    stamp = {
        **action,
        "leadId": identifier,
        "eventId": "crm-result",
        "appointmentId": "visit-" + identifier,
        "occurredAt": datetime.now(UTC).isoformat(),
        "version": 1,
    }
    path = "/api/v1/hooks/crm/north/sales"
    assert hook(client, path, stand.key, stamp).status_code == 401
    assert hook(client, path, stand.signing, stamp, -301).status_code == 401
    receipt = hook(client, path, stand.signing, stamp).raise_for_status().json()
    assert hook(client, path, stand.signing, stamp).json() == receipt
    assert hook(client, path, stand.signing, {**stamp, "minutes": 127}).status_code == 409
    report = client.get(SALES).json()[0]
    assert report["complaint"] and report["minutes"] == 16 and report["stage"] == "visited"
    assert not worker.once(("crm",))


def test_undelivered_notice_and_retry(crm):
    client, db, settings, stand, _ = crm
    worker, body = request_body(client, db, settings)
    identifier = client.post(LEADS, headers=KEY, json=body).raise_for_status().json()["id"]
    stand.offline = True
    for _ in range(5):
        due(db)
        assert worker.once(("crm",))
    report = client.get(SALES).json()[0]
    assert report["delivery"] == "failed" and report["attempts"] == 5
    with db.transaction() as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM events WHERE type='job.failed'").fetchone()["n"]
            == 1
        )
    stand.offline = False
    assert client.post(SALES + "/" + identifier + "/retry").status_code == 202
    assert worker.once(("crm",))
    assert list(stand.leads) == [identifier]
    assert client.get(SALES).json()[0]["delivery"] == "complete"
    cancelled = (
        client.post(LEADS + "/" + identifier + "/cancel", params={"expected": 1})
        .raise_for_status()
        .json()
    )
    assert cancelled["stage"] == "cancelled" and worker.once(("crm",))
    assert stand.leads[identifier]["stage"] == "cancelled"
    assert stand.leads[identifier]["layoutUrl"] is None
    assert client.get(SALES + "/" + identifier + "/layout").status_code == 404


def test_guest_proof_limits_and_sale_during_booking(crm):
    admin, db, settings, stand, mail = crm
    with httpx.Client(base_url=settings.origin, trust_env=False) as client:
        client.post("/api/v1/session")
        worker, body = request_body(client, db, settings)
        body["email"] = "buyer@example.com"
        assert client.post(LEADS, headers=KEY, json=body).status_code == 403

        def issue():
            challenge = (
                client.post(CONTACTS, json={"email": body["email"]}).raise_for_status().json()["id"]
            )
            code = re.search(r"Код ([0-9]{6})", mail.messages[-1])[1]
            return {"challenge": challenge, "code": code}

        first = issue()
        for _ in range(5):
            wrong = {**first, "code": f"{(int(first['code']) + 1) % 1000000:06d}"}
            assert client.post(CONTACTS + "/verify", json=wrong).status_code == 403
        assert client.post(CONTACTS + "/verify", json=first).status_code == 403
        next_code = issue()
        verified = client.post(CONTACTS + "/verify", json=next_code).raise_for_status().json()
        body["confirmation"] = verified["id"]
        assert verified["email"] == body["email"]
        assert client.post(CONTACTS + "/verify", json=next_code).status_code == 403
        with db.transaction() as conn:
            conn.execute("UPDATE units SET status='sold' WHERE id='a12'")
        assert client.post(LEADS, headers=KEY, json=body).status_code == 422
        assert not worker.once(("crm",))
        assert not admin.get(SALES).json()
        body["unitId"] = "a24"
        assert client.post(LEADS, headers=KEY, json=body).status_code == 201
        assert worker.once(("crm",))
        assert stand.calls[0]["email"] == body["email"]
        another = {
            **body,
            "appointmentAt": (datetime.now(UTC) + timedelta(days=2))
            .replace(minute=0, second=0, microsecond=0)
            .isoformat(),
        }
        assert (
            client.post(LEADS, headers={"Idempotency-Key": "second"}, json=another).status_code
            == 403
        )


@pytest.mark.parametrize("recipient", [MAIL, "guest@example.org"])
def test_profile_can_manage_guest_visit_only_with_same_address(crm, recipient):
    _, db, settings, stand, mail = crm
    with httpx.Client(base_url=settings.origin, trust_env=False) as client:
        project = client.post("/api/v1/session").raise_for_status().json()["projects"][0]["id"]
        worker, body = request_body(client, db, settings)
        body["email"] = recipient
        challenge = client.post(CONTACTS, json={"email": recipient}).raise_for_status().json()["id"]
        code = re.search(r"Код ([0-9]{6})", mail.messages[-1])[1]
        verification = client.post(
            CONTACTS + "/verify", json={"challenge": challenge, "code": code}
        ).raise_for_status()
        body["confirmation"] = verification.json()["id"]
        lead = client.post(LEADS, headers=KEY, json=body).raise_for_status().json()
        client.post("/api/v1/auth/email", json={"email": MAIL}).raise_for_status()
        link = re.search(r"#login=([\w-]+)", mail.messages[-1])[1]
        info = client.post("/api/v1/auth/verify", json={"token": link}).raise_for_status().json()
        assert {item["id"] for item in info["projects"]} >= {project}
        client.headers["X-Project-Id"] = project
        assert worker.once(("crm",)) and len(stand.calls) == 1
        visits = client.get(LEADS).raise_for_status().json()
        assert [row["id"] for row in visits] == ([lead["id"]] if recipient == MAIL else [])
        cancel = client.post(
            LEADS + "/" + lead["id"] + "/cancel", params={"expected": lead["revision"]}
        )
        assert cancel.status_code == (200 if recipient == MAIL else 403)


def test_keep_open_meetings_on_original_crm_and_withdraw_after_switch(crm):
    from tests.test_company import SETUP, request_from

    client, db, settings, stand, _ = crm
    worker, body = request_body(client, db, settings)
    lead = client.post(LEADS, headers=KEY, json=body).raise_for_status().json()
    from spacefit.repository.company import required_channels

    update = request_from(client.get(SETUP).json())
    update["profile"]["organization"]["channels"]["crm"] = None
    assert client.put(SETUP, json=update).status_code == 422
    assert worker.once(("crm",))
    assert client.put(SETUP, json=update).status_code == 422
    client.put(
        SALES + "/" + lead["id"], json={"stage": "cancelled", "expected": 1, "minutes": 2}
    ).raise_for_status()
    assert client.put(SETUP, json=update).status_code == 422
    assert worker.once(("crm",))
    assert client.put(SETUP, json=update).status_code == 200
    with db.transaction() as conn:
        assert required_channels(conn, settings.tenant)["crm"]
    assert client.delete("/api/v1/project").status_code == 202
    with db.transaction() as conn:
        assert required_channels(conn, settings.tenant)["crm"]
    assert worker.once(("crm",))
    with db.transaction() as conn:
        assert not required_channels(conn, settings.tenant)["crm"]
    old = stand.leads[lead["id"]]
    assert old["withdrawn"] and "email" not in old and "layoutUrl" not in old
