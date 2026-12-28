import json
import socket
from datetime import UTC, datetime, timedelta
from time import time

import httpx
import pytest

from scripts.probe import check, summarize
from spacefit.domain.metrics import ModelStats, Monitor, signals
from spacefit.repository.jobs import PgQueue, enqueue
from spacefit.repository.monitoring import PgMonitoring
from spacefit.service.monitoring import Telemetry
from spacefit.worker import Worker
from tests.test_catalog import ADMIN, start
from tests.test_rollout import OPERATOR

MONITOR = ADMIN + "/monitor"


def test_monthly_observation_without_samples_and_duplicates(tmp_path):
    log = tmp_path / "probe.jsonl"
    start_at = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        {"at": (start_at + timedelta(seconds=i)).isoformat(), "ok": ok, "elapsedMs": 25}
        for i, ok in [(0, True), (1, True), (30, False), (31, True), (90, True)]
    ]
    log.write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = summarize(log, "2026-01", start_at + timedelta(minutes=2))
    assert result["expected"] == 4 and result["success"] == 2
    assert result["failed"] == 1 and result["missing"] == 1
    assert result["passed"] is None and not result["complete"]
    assert result["availabilityObserved"] == pytest.approx(2 / 3)
    assert result["lowerBound"] == 0.5
    future = summarize(log, "2026-02", start_at)
    assert future["expected"] == 0 and future["availabilityObserved"] is None
    with pytest.raises(ValueError):
        check("http://partner.example.org")
    with pytest.raises(ValueError):
        check("https://example.org/?private=1")


def test_probe_counts_timeout_or_unreachable():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        data = check(f"http://127.0.0.1:{sock.getsockname()[1]}")
    assert not data["status"] and not data["ok"]


@pytest.mark.integration
def test_lease_age_route_mask_drift_and_retry(operator):
    client, db, settings = operator
    assert check(settings.origin)["ok"]
    with httpx.Client(base_url=settings.origin, trust_env=False) as outsider:
        outsider.post("/api/v1/session")
        assert outsider.get(MONITOR).status_code == 403
    clock = PgMonitoring(db)
    clock.heartbeat("one", ("search", "export"), 3)
    url = start(client)
    assert client.get("/api/v1/layouts/unpublished-layout").status_code == 404
    with db.transaction() as conn:
        conn.execute("UPDATE jobs SET ready_at=now()-interval '65 seconds' WHERE kind='search'")
        future = enqueue(conn, OPERATOR, "resync", {})
        conn.execute("UPDATE jobs SET ready_at=now()+interval '1 hour' WHERE id=%s", (future,))
        item = enqueue(conn, OPERATOR.model_copy(update={"project": "gone"}), "purge", {})
    queue = PgQueue(db)
    lost = queue.claim(("purge",))
    assert lost is not None
    queue.fail(lost, "StorageOffline", False)
    initial = client.get(MONITOR).raise_for_status().json()
    assert "unpublished-layout" not in json.dumps(initial) and "operator@" not in json.dumps(
        initial
    )
    rows = {r["kind"]: r for r in initial["queue"]}
    assert rows["resync"]["scheduled"] == 1 and rows["resync"]["ageSeconds"] == 0
    assert (
        rows["search"]["workers"] == 3
        and rows["search"]["pending"] == 1
        and rows["search"]["ageSeconds"] >= 65
    )
    route = next(
        r for r in initial["endpoints"] if r["operation"].startswith("GET /api/v1/layouts/")
    )
    assert route["operation"].endswith("{identifier}") and route["clientErrors"] == 1
    assert any("search" in warning for warning in initial["signals"])
    assert initial["incidents"][0]["id"] == item
    retry = ADMIN + "/incidents/" + item + "/retry"
    assert client.post(retry).status_code == 204
    assert client.post(retry).status_code == 409
    retry_job = queue.claim(("purge",))
    assert retry_job is not None and retry_job.id == item
    worker = Worker(db, settings)
    assert worker.once(("search",))
    assert client.get(url).json()["state"] == "complete"
    dashboard = Monitor.model_validate(client.get(MONITOR).json())
    assert dashboard.searches.answered == 1
    assert dashboard.searches.p95_ms is not None and dashboard.searches.p95_ms >= 0
    assert not dashboard.incidents
    stats = ModelStats(
        source="photo",
        version="v1",
        lane="primary",
        inputs=50,
        failed=4,
        warnings=30,
        p95_ms=500,
        reviewed=20,
        corrected=8,
        reference_count=100,
        reference_warnings=10,
        width_px=420,
        reference_width_px=620,
    )
    alerts = signals(dashboard.model_copy(update={"models": (stats,)}))
    assert len([a for a in alerts if "photo" in a]) == 3


@pytest.mark.integration
def test_counters_do_not_duplicate_a_committed_batch_after_lost_response(operator, monkeypatch):
    client, db, settings = operator
    meter = PgMonitoring(db)
    record = meter.record
    metrics = Telemetry(meter)
    for i in range(20):
        metrics.observe("north", "GET /test", 500 if i == 0 else 200, 50 if i < 19 else 180000)

    def ambiguous(*args):
        record(*args)
        raise TimeoutError()

    monkeypatch.setattr(meter, "record", ambiguous)
    metrics.flush()
    metrics.observe("north", "GET /late", 200, 450)
    monkeypatch.setattr(meter, "record", record)
    metrics.flush()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO organizations(id,name,catalog_revision) VALUES('remote','Other','r')"
        )
    meter.record("other-organization", {("remote", "GET /remote", 5, 100, int(time()) // 60): 50})
    data = client.get(MONITOR).raise_for_status().json()
    results = {item["operation"]: item for item in data["endpoints"]}
    assert "GET /remote" not in results and results["GET /test"]["requests"] == 20
    assert results["GET /test"]["p95UpperMs"] == 50 and results["GET /late"]["p95UpperMs"] == 500
    assert any("5xx" in text for text in data["signals"])
    with db.transaction() as conn:
        conn.execute(
            "UPDATE http_measurements SET recorded_at=now()-interval '91 days' WHERE org='remote'"
        )
    meter.prune()
    with db.transaction() as conn:
        assert not conn.execute("SELECT org FROM http_measurements WHERE org='remote'").fetchall()


@pytest.mark.integration
def test_recover_withdrawal_after_erasure_without_restoring_contact(crm):
    from tests.test_visits import KEY, LEADS, due, request_body

    client, db, settings, partner, _ = crm
    worker, body = request_body(client, db, settings)
    lead = client.post(LEADS, headers=KEY, json=body).raise_for_status().json()["id"]
    assert worker.once(("crm",))
    partner.offline = True
    assert client.delete("/api/v1/project").status_code == 202
    for _ in range(5):
        due(db)
        assert worker.once(("crm",))
    dashboard = client.get(MONITOR).raise_for_status().json()
    assert dashboard["alertCrm"] == 0 and len(dashboard["incidents"]) == 1
    incident = dashboard["incidents"][0]
    assert incident["kind"] == "withdraw" and body["email"] not in json.dumps(dashboard)
    partner.offline = False
    url = ADMIN + "/incidents/" + incident["id"] + "/retry"
    assert client.post(url).status_code == 204
    assert worker.once(("crm",))
    assert client.post(url).status_code == 409
    assert partner.leads[lead]["withdrawn"] and "email" not in partner.leads[lead]
    assert not client.get(MONITOR).json()["incidents"]


def test_exact_month_gate(tmp_path):
    log = tmp_path / "february.jsonl"
    start_at = datetime(2026, 2, 1, tzinfo=UTC)
    finish = datetime(2026, 3, 1, tzinfo=UTC)
    count = int((finish - start_at).total_seconds() // 30)
    failed = count // 1000
    with log.open("w") as stream:
        for i in range(count):
            print(
                json.dumps(
                    {
                        "at": (start_at + timedelta(seconds=i * 30)).isoformat(),
                        "ok": i >= failed,
                        "elapsedMs": 5,
                    }
                ),
                file=stream,
            )
    report = summarize(log, "2026-02", finish)
    assert report["complete"] and report["passed"] and report["missing"] == 0
    with log.open("a") as stream:
        print(
            json.dumps(
                {"at": (finish - timedelta(seconds=10)).isoformat(), "ok": False, "elapsedMs": 6300}
            ),
            file=stream,
        )
    assert summarize(log, "2026-02", finish)["passed"] is False
