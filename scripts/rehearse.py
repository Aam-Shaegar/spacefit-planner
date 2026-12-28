import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import httpx
import pyotp

from scripts.local import api, environment, free_port, postgres, process, storage
from scripts.smoke import smoke
from spacefit.config import Settings
from spacefit.domain.recovery import Receipt
from spacefit.repository.db import Database, migrate
from spacefit.repository.recovery import inventory
from spacefit.repository.seed import seed
from spacefit.repository.staff import grant
from spacefit.worker import Worker
from tests.checkout import CheckoutStand
from tests.partner import CrmStand, hook, mailbox_server, serve
from tests.vision_lab import drawing, serve_model

MAIL = "operator@example.com"
HOOK = "/api/v1/hooks/payment/north/store"
ADMIN = "/api/v1/admin"
KEY = {"Idempotency-Key": "rehearsal"}


def login(client, mailbox):
    client.post("/api/v1/session").raise_for_status()
    client.post("/api/v1/auth/email", json={"email": MAIL}).raise_for_status()
    match = re.search(r"#login=([\w-]+)", mailbox.messages[-1])
    assert match
    token = match[1]
    result = client.post("/api/v1/auth/verify", json={"token": token}).raise_for_status().json()
    assert result["actor"] == "operator"
    return result["projects"][0]["id"]


def capture(client, db, mailbox, factor, crm, checkout):
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO people(id,email,verified_at) VALUES('operator',%s,now())", (MAIL,)
        )
    project = login(client, mailbox)
    with db.transaction() as conn:
        grant(conn, "north", MAIL, "admin")
    client.post("/api/v1/auth/factor", json={"code": pyotp.TOTP(factor).now()}).raise_for_status()
    profile = client.get(ADMIN).raise_for_status().json()["organization"]
    profile["channels"].update(crm="sales", payment="store")
    client.put(ADMIN + "/organization", json=profile).raise_for_status()
    worker = Worker(db, Settings.load())
    body = {
        "catalogRevision": "north-42",
        "furnitureRevision": "home-7",
        "route": {"from": "entrance", "to": "balcony", "widthMm": 800},
    }
    job = client.post("/api/v1/searches", headers=KEY, json=body).raise_for_status().json()["id"]
    assert worker.once(("search",))
    card = client.get("/api/v1/searches/" + job).raise_for_status().json()["results"][0]
    assert card["status"] == "verified"
    layout = card["layoutId"]
    link = client.post("/api/v1/shares", json={"layoutId": layout}).raise_for_status().json()["url"]
    export = client.post("/api/v1/layouts/" + layout + "/exports").raise_for_status().json()["id"]
    assert worker.once(("export",))
    picture, _ = drawing(project, False)
    source = client.post("/api/v1/assets", content=picture).raise_for_status().json()["id"]
    request = {"assetId": source, "page": 0}
    layer = client.post("/api/v1/extractions", json=request).raise_for_status().json()["id"]
    assert worker.once(("extract",))
    contents = {}
    for path in ("assets/" + source + "/0", "extractions/" + layer, "exports/" + export):
        data = client.get("/api/v1/" + path).raise_for_status().content
        contents[path] = sha256(data).hexdigest()
    archive = BytesIO()
    with ZipFile(archive, "w") as batch:
        batch.writestr("p17.png", picture)
    client.post(ADMIN + "/drawings", content=archive.getvalue()).raise_for_status()
    assert worker.queue.claim(("import",))
    order = (
        client.post("/api/v1/orders", json=checkout.offer, headers=KEY)
        .raise_for_status()
        .json()["order"]
    )
    event = checkout.event(order["id"])
    hook(client, HOOK, checkout.signing, event).raise_for_status()
    slot = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    lead = {
        "unitId": "a12",
        "layoutId": layout,
        "email": MAIL,
        "appointmentAt": slot.isoformat(),
        "consentVersion": 1,
        "consent": True,
    }
    client.post("/api/v1/leads", json=lead, headers=KEY).raise_for_status()
    crm.connection_lost = True
    assert worker.once(("crm",)) and len(crm.calls) == 1
    assert client.get("/api/v1/sales").raise_for_status().json()[0]["delivery"] == "pending"
    with db.transaction() as conn:
        counts = inventory(conn).counts
    return {
        "contents": contents,
        "project": project,
        "layout": layout,
        "share": link.split("=")[-1],
        "event": event,
        "session": client.cookies["sf_session_" + str(client.base_url.port)],
        "counts": counts,
    }


def validate(client, db, mailbox, crm, checkout, record):
    client.cookies.set("sf_session_" + str(client.base_url.port), record["session"])
    assert client.get("/api/v1/identity").status_code == 401
    client.cookies.clear()
    link = client.post("/api/v1/shared", json={"token": record["share"]}).raise_for_status().json()
    assert link["id"] == record["layout"] and link["clearanceMm"]["lowerBound"] == 900
    login(client, mailbox)
    client.headers["X-Project-Id"] = record["project"]
    for path, expected in record["contents"].items():
        contents = client.get("/api/v1/" + path).raise_for_status().content
        assert sha256(contents).hexdigest() == expected, path
    worker = Worker(db, Settings.load())
    assert worker.once(("import",))
    limit = time.monotonic() + 15
    while not worker.once(("crm",)):
        if time.monotonic() > limit:
            raise TimeoutError("Не вернулось задание CRM")
        time.sleep(0.1)
    assert len(crm.calls) == 2 and crm.calls[0] == crm.calls[1]
    assert len(crm.leads) == len(crm.receipts) == 1
    hook(client, HOOK, checkout.signing, record["event"]).raise_for_status()
    assert client.get("/api/v1/balance").raise_for_status().json()["credits"] == 1
    with db.transaction() as conn:
        state = inventory(conn)
        delivery = conn.execute(
            "SELECT id,delivered_at FROM events WHERE type='lead.upsert'"
        ).fetchone()
        assert delivery["delivered_at"] and delivery["id"] in crm.receipts
        assert conn.execute("SELECT count(*) AS n FROM catalog_drawings").fetchone()["n"] == 1
    assert state.counts["payment_receipts"] == state.counts["ledger"] == len(checkout.received) == 1
    return {
        "sessionRevoked": True,
        "testShareReadable": True,
        "identicalResponses": len(record["contents"]),
        "recoveredZip": True,
        "crmCalls": len(crm.calls),
        "crmMeetings": len(crm.leads),
        "providerOrders": len(checkout.received),
        "creditsAfterReplay": 1,
    }


def backup(root, action, env, fingerprint=None, reject=False):
    key = "recipients" if action == "backup" else "identity"
    params = ["--sha256", fingerprint] if fingerprint else []
    if action == "restore":
        params.append("--development-shares")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "spacefit.backup",
            action,
            str(root / "copy.age"),
            "--key",
            str(root / key),
            "--scratch",
            str(root),
            *params,
        ],
        env={**environment(), **env},
        capture_output=True,
        timeout=90,
        check=False,
    )
    if reject:
        assert result.returncode == 1 and not result.stdout
        return None
    if result.returncode:
        raise RuntimeError(result.stderr.decode()[-350:])
    response = Receipt.model_validate_json(result.stdout)
    assert response.action == action and response.objects == 4
    return response.model_dump(mode="json", by_alias=True)


def reconcile(root, dsn, crm, payment, outcome):
    packet = crm.calls[0]
    appointment = {
        "channel": "sales",
        "id": packet["leadId"],
        "stage": packet["stage"],
        "revision": packet["revision"],
        "withdrawn": False,
        "appointmentId": crm.receipts[packet["eventId"]]["appointmentId"],
    }
    order = {
        "channel": "store",
        "id": payment["orderId"],
        **{key: payment[key] for key in ("providerId", "status", "amount", "currency")},
    }
    export = root / "register.json"
    export.write_text(
        json.dumps({"version": 1, "org": "north", "appointments": [appointment], "orders": [order]})
    )
    result = subprocess.run(
        [sys.executable, "-m", "spacefit.reconcile", "--org", "north", str(export)],
        env={**environment(), "SPACEFIT_RECONCILE_DSN": dsn},
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == outcome, result.stderr.decode()[-150:]
    return sorted(item["reason"] for item in json.loads(result.stdout)["differences"])


def rollback(root, previous, env, port):
    if not re.fullmatch("[a-f0-9]{40}", previous):
        raise ValueError("Укажите полный хеш проверенной предыдущей версии")
    subprocess.run(["git", "merge-base", "--is-ancestor", previous, "HEAD"], check=True)
    target = root / "previous"
    exported = subprocess.check_output(["git", "archive", previous, "spacefit", "migrations"])
    with tarfile.open(fileobj=BytesIO(exported)) as archive:
        archive.extractall(target, filter="data")
    with (
        api(env, port, target),
        process(
            sys.executable, "-m", "spacefit.cli", "worker", "--kinds", "search", env=env, cwd=target
        ),
    ):
        smoke(env["SPACEFIT_ORIGIN"])
    return {"commit": previous, "sf01": True, "sf02": True}


@contextmanager
def installation(root, model, common):
    with postgres(root) as dsn, storage(root) as files:
        env = {**common, **files, "SPACEFIT_DATABASE_URL": dsn}
        os.environ.update(env)
        allowed = files["SPACEFIT_S3_ENDPOINT"] + "/" + files["SPACEFIT_S3_BUCKET"]
        with serve_model(model, "SPACEFIT_ML", allowed):
            for name in ("SPACEFIT_ML_URL", "SPACEFIT_ML_VERSION", "SPACEFIT_ML_SHA256"):
                env[name] = os.environ[name]
            yield env


def run(root, model, previous):
    if not __debug__:
        raise ValueError("Для проверок требуется обычный режим Python")
    for name in list(os.environ):
        if name.startswith("SPACEFIT_"):
            del os.environ[name]
    for args in (
        ["-o", str(root / "identity")],
        ["-y", "-o", str(root / "recipients"), str(root / "identity")],
    ):
        subprocess.run(["age-keygen", *args], check=True, capture_output=True, env=environment())
    crm = CrmStand()
    checkout = CheckoutStand()
    factor = pyotp.random_base32()
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    with (
        serve(crm) as crm_url,
        serve(checkout) as checkout_url,
        mailbox_server() as (mailbox, smtp),
    ):
        common = {
            "SPACEFIT_ENV": "development",
            "SPACEFIT_ORG": "north",
            "SPACEFIT_ORIGIN": origin,
            "SPACEFIT_ML_KEY": token_urlsafe(34),
            "SPACEFIT_CONTACT_KEY": token_urlsafe(36),
            "SPACEFIT_TOTP_KEYS": json.dumps({"north/operator": factor}),
            "SPACEFIT_CRM_PROFILES": crm.profile(crm_url),
            "SPACEFIT_PAYMENT_PROFILES": checkout.profile(checkout_url),
            "SPACEFIT_SMTP_HOST": "127.0.0.1",
            "SPACEFIT_SMTP_PORT": str(smtp),
            "SPACEFIT_SMTP_TLS": "0",
        }
        with installation(root / "source", model, common) as source:
            migrate(source["SPACEFIT_DATABASE_URL"])
            with closing(Database(source["SPACEFIT_DATABASE_URL"])) as db:
                seed(db, 1)
                with (
                    api(source, port),
                    httpx.Client(base_url=origin, trust_env=False, timeout=20) as client,
                ):
                    record = capture(client, db, mailbox, factor, crm, checkout)
                    saved = backup(root, "backup", source)
                    started = time.monotonic()
                    stopped = datetime.now(UTC)
        receipt = saved["sha256"]
        report = {
            "backup": saved,
            "counts": record["counts"],
            "stoppedAt": stopped.isoformat(),
            "snapshotAgeSeconds": round(
                (stopped - datetime.fromisoformat(saved["at"])).total_seconds(), 3
            ),
        }
        altered = ("a" if receipt[0] != "a" else "b") + receipt[1:]
        backup(root, "verify", {}, altered, True)
        report["mismatchedReceiptRejected"] = True
        report["verify"] = backup(root, "verify", {}, receipt)
        with installation(root / "target", model, common) as target:
            restore = {
                name.replace("SPACEFIT_", "SPACEFIT_RESTORE_", 1): value
                for name, value in target.items()
                if name.startswith(("SPACEFIT_S3_", "SPACEFIT_DATABASE_"))
            }
            restore["SPACEFIT_ENV"] = "development"
            report["restore"] = backup(root, "restore", restore, receipt)
            assert migrate(target["SPACEFIT_DATABASE_URL"]) == []
            with closing(Database(target["SPACEFIT_DATABASE_URL"])) as db, api(target, port):
                with db.transaction() as conn:
                    assert inventory(conn).counts == record["counts"]
                before = reconcile(root, target["SPACEFIT_DATABASE_URL"], crm, record["event"], 2)
                assert before == ["mismatch", "unacknowledged"]
                report["beforeRetry"] = before
                with httpx.Client(base_url=origin, trust_env=False, timeout=20) as client:
                    report["checks"] = validate(client, db, mailbox, crm, checkout, record)
                after = reconcile(root, target["SPACEFIT_DATABASE_URL"], crm, record["event"], 0)
                assert not after
                report["afterRetry"] = after
                with process(
                    sys.executable, "-m", "spacefit.cli", "worker", "--kinds", "search", env=target
                ):
                    smoke(origin)
                    report["recoverySeconds"] = round(time.monotonic() - started, 3)
                    report["sf01"] = report["sf02"] = True
            backup(root, "restore", restore, receipt, True)
            report["occupiedTargetRejected"] = True
            if previous:
                report["applicationRollback"] = rollback(root, previous, target, port)
                assert migrate(target["SPACEFIT_DATABASE_URL"]) == []
                with (
                    api(target, port),
                    process(
                        sys.executable,
                        "-m",
                        "spacefit.cli",
                        "worker",
                        "--kinds",
                        "search",
                        env=target,
                    ),
                ):
                    smoke(origin)
                report["redeploy"] = True
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, default=Path(".local/models/v1"))
    parser.add_argument("--previous")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sf-rehearsal-", dir="/tmp") as work:
        result = run(Path(work), args.model, args.previous)
    content = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(content + "\n")
    print(content)


if __name__ == "__main__":
    main()
