from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
from uuid import uuid4

import httpx
import pytest

from spacefit.domain.assets import Asset
from spacefit.domain.search import Scope
from spacefit.domain.vision import Assignment, ExtractRequest
from spacefit.example import home, passage, room_plan
from spacefit.repository.assets import PgAssets
from spacefit.repository.jobs import PgQueue
from spacefit.repository.plans import PgPlanRepository
from spacefit.repository.vision import PgVision
from spacefit.service.errors import BadInput
from spacefit.worker import Worker
from tests.checkout import CheckoutStand
from tests.partner import hook, serve

pytestmark = pytest.mark.integration
ORDER = "/api/v1/orders"
BALANCE = "/api/v1/balance"
WEBHOOK = "/api/v1/hooks/payment/north/store"
QUOTE = "/api/v1/comparisons/quote"
SEARCH = "/api/v1/searches"
ADMIN = "/api/v1/admin"
KEY = {"Idempotency-Key": "checkout-1"}


@pytest.fixture
def store(monkeypatch, request):
    checkout = CheckoutStand()
    with serve(checkout) as address:
        monkeypatch.setenv("SPACEFIT_PAYMENT_PROFILES", checkout.profile(address))
        client, db, settings = request.getfixturevalue("operator")
        profile = client.get(ADMIN).json()["organization"]
        profile["channels"]["payment"] = "store"
        profile["tariff"].update({"planLimit": 1, "complexMonth": 450000, "onboarding": 715000})
        client.put(ADMIN + "/organization", json=profile).raise_for_status()
        assert client.get(BALANCE).json()["offer"] == checkout.offer
        yield client, db, settings, checkout


def pay(client, checkout):
    order = client.post(ORDER, json=checkout.offer, headers=KEY).raise_for_status().json()["order"]
    event = checkout.event(order["id"])
    hook(client, WEBHOOK, checkout.signing, event).raise_for_status()
    return event


def test_repeated_checkout_and_parallel_payment_notifications_credit_once(store):
    client, db, settings, checkout = store
    with httpx.Client(base_url=settings.origin, trust_env=False) as guest:
        guest.post("/api/v1/session")
        assert guest.post(ORDER, json=checkout.offer, headers=KEY).status_code == 403
    assert client.post(ORDER, json={**checkout.offer, "amount": 1}, headers=KEY).status_code == 422
    checkout.disconnect = True
    assert client.post(ORDER, json=checkout.offer, headers=KEY).status_code == 503
    order_id = next(iter(checkout.received))
    assert client.get(ORDER + "/" + order_id).json()["status"] == "pending"
    checkout.redirect = True
    assert client.post(ORDER, json=checkout.offer, headers=KEY).status_code == 503
    checkout.redirect = False
    accepted = client.post(ORDER, json=checkout.offer, headers=KEY).raise_for_status().json()
    identifier = accepted["order"]["id"]
    assert checkout.calls == [checkout.received[identifier]] * 3
    assert accepted["checkoutUrl"] == checkout.address + "/pay/" + identifier
    path = ORDER + "/" + identifier
    assert client.get(path).json()["status"] == "pending"
    assert client.post(path + "/resume").json() == accepted
    assert client.get(BALANCE).json()["credits"] == 0
    event = checkout.event(identifier)
    assert hook(client, WEBHOOK, checkout.key, event).status_code == 401
    assert hook(client, WEBHOOK, checkout.signing, event, -310).status_code == 401
    for invalid in ({"amount": 1}, {"currency": "EUR"}, {"providerId": "other"}, {"amount": True}):
        assert hook(client, WEBHOOK, checkout.signing, {**event, **invalid}).status_code == 422
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda i: hook(
                    client, WEBHOOK, checkout.signing, {**event, "eventId": "event-" + str(i % 2)}
                ),
                range(12),
            )
        )
    assert all(r.status_code == 200 and r.json()["id"] == identifier for r in results)
    assert client.post(ORDER, json=checkout.offer, headers=KEY).json()["checkoutUrl"] is None
    status = client.get(BALANCE).raise_for_status().json()
    assert status["credits"] == 1 and len(status["entries"]) == len(status["orders"]) == 1
    assert client.get("/api/v1/identity").json()["credits"] == 1
    assert "checkoutUrl" not in str(status)
    assert (
        hook(
            client, WEBHOOK, checkout.signing, {**event, "eventId": "event-1", "status": "refunded"}
        ).status_code
        == 409
    )
    refund = checkout.event(identifier, eventId="refund", status="refunded")
    for notice in (refund, refund, event):
        assert hook(client, WEBHOOK, checkout.signing, notice).status_code == 200
    assert client.get(path).json()["status"] == "refunded"
    assert client.get(BALANCE).json()["credits"] == 0
    with db.transaction() as conn:
        assert conn.execute("SELECT count(*) AS total FROM ledger").fetchone()["total"] == 2


def test_unpaid_cancellation_cannot_credit_or_override_another_provider(store):
    client, _, _, checkout = store
    identifier = client.post(ORDER, json=checkout.offer, headers=KEY).json()["order"]["id"]
    event = checkout.event(identifier, status="cancelled")
    assert hook(client, WEBHOOK, checkout.signing, event).status_code == 200
    assert (
        hook(
            client, WEBHOOK, checkout.signing, checkout.event(identifier, eventId="after")
        ).status_code
        == 409
    )
    assert not client.get(BALANCE).json()["entries"]
    assert client.get(ORDER + "/" + identifier).json()["status"] == "cancelled"


def asset(db, scope):
    data = b"synthetic"
    PgAssets(db).register(
        scope,
        Asset(
            id="drawing",
            size=len(data),
            sha256=sha256(data).hexdigest(),
            mime="image/png",
            pages=((500, 400),),
        ),
    )


def example(client, db):
    project = client.get("/api/v1/identity").json()["projects"][0]["id"]
    scope = Scope(org="north", project=project, actor="operator")
    asset(db, scope)
    repo = PgPlanRepository(db)
    repo.append(scope, room_plan(revision="initial"), None, asset_id="drawing", page=0)
    repo.append(scope, room_plan(revision="personal"), "initial")
    return scope, {
        "furnitureRevision": "home-7",
        "catalogRevision": "north-42",
        "planRevisions": ["personal"],
        "route": passage().model_dump(by_alias=True),
    }


def submit(client, query, operation=None, key=None):
    headers = {"Idempotency-Key": key or uuid4().hex}
    if operation:
        headers["X-Comparison-Id"] = operation
    return client.post(SEARCH, headers=headers, json=query)


def test_comparison_reserve_success_failed_retry_and_erase(store):
    client, db, settings, checkout = store
    scope, query = example(client, db)
    catalog = {**query, "planRevisions": []}
    assert client.post(QUOTE, json=catalog).json()["units"] == 0
    assert submit(client, catalog).status_code == 202
    worker = Worker(db, settings)
    assert worker.once(("search",))
    quote = client.post(QUOTE, json=query).json()
    assert quote["units"] == 1 and quote["credits"] == 0
    operation = quote["operation"]
    assert submit(client, query, operation).status_code == 422
    pay(client, checkout)
    assert submit(client, query).status_code == 422
    assert submit(client, query, "mismatch").status_code == 422
    key = "first"
    result = submit(client, query, operation, key).raise_for_status().json()
    assert result == submit(client, query, operation, key).json()
    assert submit(client, query, operation).status_code == 409
    assert client.post(QUOTE, json=query).json()["pending"] == result["id"]
    status = client.get(BALANCE).json()
    assert status["credits"] == 0 and status["reserved"] == 1 and len(status["entries"]) == 1
    queue = PgQueue(db)
    job = queue.claim(("search",))
    assert job is not None
    queue.fail(job, "TechnicalError", False)
    assert client.get(BALANCE).json()["credits"] == 1
    assert submit(client, query, operation).status_code == 202
    assert worker.once(("search",))
    assert client.post(QUOTE, json=query).json()["units"] == 0
    other = home().model_copy(update={"id": "same-items", "parent_id": "home-7"})
    PgPlanRepository(db).save_furniture(scope, other)
    assert submit(client, {**query, "furnitureRevision": other.id}).status_code == 202
    assert worker.once(("search",))
    balance = client.get(BALANCE).json()
    assert balance["reserved"] == balance["credits"] == 0
    assert [row["units"] for row in balance["entries"]] == [-1, 1]
    assert client.delete("/api/v1/project").status_code == 202
    assert client.get(BALANCE).json() == balance


def test_ambiguous_clearance_does_not_consume_and_parallel_spending_is_bounded(store):
    client, db, settings, checkout = store
    scope, query = example(client, db)
    pay(client, checkout)
    pinned = home(True)
    changed = pinned.replace_item(
        pinned.items[0].model_copy(update={"depth_mm": 1100}), "deep-sofa"
    )
    PgPlanRepository(db).save_furniture(scope, changed)
    requests = [
        {**query, "furnitureRevision": changed.id, "route": {**query["route"], "widthMm": w}}
        for w in [800, 790]
    ]
    operations = [client.post(QUOTE, json=q).json()["operation"] for q in requests]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda i: submit(client, requests[i], operations[i]), range(2)))
    assert sorted(r.status_code for r in results) == [202, 422]
    assert client.get(BALANCE).json()["reserved"] == 1
    assert Worker(db, settings).once(("search",))
    identifier = next(r.json()["id"] for r in results if r.status_code == 202)
    progress = client.get(SEARCH + "/" + identifier).json()["results"][0]
    assert progress["status"] == "needs_measurement"
    assert client.get(BALANCE).json()["credits"] == 1
    assert (
        submit(client, query, client.post(QUOTE, json=query).json()["operation"]).status_code == 202
    )
    assert client.get(BALANCE).json()["reserved"] == 1
    assert client.delete("/api/v1/project").status_code == 202
    assert client.get(BALANCE).json()["credits"] == 1


def test_organization_plan_quota_shadow_technical_failure_and_statement(store):
    client, db, _, _ = store
    scope = Scope(org="north", project="catalog", actor="operator")
    asset(db, scope)
    vision = PgVision(db)
    request = ExtractRequest(asset_id="drawing", page=0)
    assignment = Assignment(lane="primary", version="one")
    queue = PgQueue(db)
    path = ADMIN + "/billing"
    initial = client.get(path).raise_for_status().json()
    assert initial["planLimit"] == 1
    assert vision.start(scope, request, assignment, None, "operation")
    assert client.get(path).json()["reserved"] == 1
    with pytest.raises(BadInput):
        vision.start(scope, request, assignment, None, "second")
    failed = queue.claim(("extract",))
    assert failed is not None
    queue.fail(failed, "Unavailable", False)
    assert client.get(path).json()["reserved"] == 0
    assert vision.start(scope, request, assignment, "two", "operation")
    for _ in range(2):
        job = queue.claim(("extract",))
        assert job is not None
        published: list[str] = []
        vision.finish(
            job,
            "f" * 64,
            17,
            {"openings": 2},
            partial(published.append, job.id),
        )
        assert published == [job.id]
        queue.complete(job)
    assert client.get(path).json()["processed"] == 1
    assert vision.start(
        scope, request, Assignment(lane="primary", version="two"), None, "operation"
    )
    with pytest.raises(BadInput):
        vision.start(scope, request, assignment, None, "second")
    summary = {
        k: initial[k] for k in ("tariff", "period", "onboarding", "complexes", "complexMonth")
    }
    report = {
        **summary,
        "compute": 15000,
        "storage": 8000,
        "review": 3200,
        "support": 3400,
        "received": 1510000,
    }
    assert initial["complexes"] == ["birch", "river"]
    assert client.post(path, json={**report, "complexes": []}).status_code == 409
    switch = ADMIN + "/complexes/river"
    command = {"active": False, "expected": "north-42"}
    revision = client.put(switch, json=command).raise_for_status().json()["id"]
    assert client.put(switch, json=command).status_code == 409
    assert client.post(path, json=report).status_code == 409
    report["complexes"] = ["birch"]
    for _ in range(2):
        assert client.post(path, json=report).status_code == 204
    changed = client.get(path).json()
    assert len(changed["statements"]) == 1 and not changed["onboarding"]
    assert changed["statements"][0]["complexes"] == ["birch"]
    assert client.put(switch, json={"active": True, "expected": revision}).status_code == 200
    assert client.get(path).json()["statements"] == changed["statements"]
    assert client.post(path, json={**report, "storage": 99000}).status_code == 409


def test_notification_before_retry_and_unrelated_authenticated_actor(store):
    client, db, settings, checkout = store
    checkout.disconnect = True
    assert client.post(ORDER, json=checkout.offer, headers=KEY).status_code == 503
    order_id = next(iter(checkout.received))
    event = checkout.event(order_id)
    assert hook(client, WEBHOOK, checkout.signing, event).status_code == 200
    assert client.post(ORDER, json=checkout.offer, headers=KEY).json()["order"]["status"] == "paid"
    assert len(checkout.calls) == 1
    with httpx.Client(base_url=settings.origin, trust_env=False) as other:
        from spacefit.domain.views import SessionInfo
        from spacefit.repository.accounts import PgAccounts

        info = SessionInfo.model_validate(other.post("/api/v1/session").json())
        token = uuid4().hex + uuid4().hex
        PgAccounts(db).issue(info, token, "other@example.org")
        other.post("/api/v1/auth/verify", json={"token": token}).raise_for_status()
        assert other.get(ORDER + "/" + order_id).status_code == 404
        assert other.post(ORDER + "/" + order_id + "/resume").status_code == 404
        assert other.get(BALANCE).json()["credits"] == 0
        assert other.get(ADMIN + "/billing").status_code == 403


def test_pending_payment_prevents_switch_and_signed_refund_stays_with_original_order(store):
    from tests.test_company import SETUP, request_from

    client, db, _, checkout = store
    order = client.post(ORDER, json=checkout.offer, headers=KEY).raise_for_status().json()["order"]
    snapshot = client.get(SETUP).json()
    body = request_from(snapshot)
    organization = body["profile"]["organization"]
    organization["channels"]["payment"] = None
    assert client.put(SETUP, json=body).status_code == 422
    assert client.put(ADMIN + "/organization", json=organization).status_code == 422
    assert client.get(SETUP).json()["version"] == snapshot["version"]
    paid = checkout.event(order["id"])
    hook(client, WEBHOOK, checkout.signing, paid).raise_for_status()
    assert client.put(SETUP, json=body).status_code == 200
    assert not client.get(BALANCE).json()["offer"]
    from spacefit.repository.company import required_channels

    with db.transaction() as conn:
        assert required_channels(conn, "north")["payments"]
    refund = checkout.event(order["id"], eventId="old-store", status="refunded")
    assert hook(client, WEBHOOK, checkout.key, refund).status_code == 401
    assert hook(client, WEBHOOK, checkout.signing, {**refund, "amount": 1}).status_code == 422
    for _ in range(2):
        hook(client, WEBHOOK, checkout.signing, refund).raise_for_status()
    assert client.get(ORDER + "/" + order["id"]).json()["status"] == "refunded"
    with db.transaction() as conn:
        assert not required_channels(conn, "north")["payments"]
        assert (
            conn.execute("SELECT count(*) AS total FROM ledger WHERE kind='refund'").fetchone()[
                "total"
            ]
            == 1
        )
