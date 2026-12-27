import json
import os
import re
import socket
import sys
import time
from base64 import b64encode
from hashlib import sha256
from secrets import token_urlsafe
from threading import Event, Thread

import httpx
import pyotp
import uvicorn
from cryptography.fernet import Fernet

from spacefit.bootstrap import application
from spacefit.config import Settings
from spacefit.domain.assets import Asset
from spacefit.domain.search import Scope
from spacefit.example import room_plan
from spacefit.repository.accounts import PgAccounts
from spacefit.repository.assets import PgAssets
from spacefit.repository.db import Database, migrate
from spacefit.repository.identity import PgIdentity
from spacefit.repository.plans import PgPlanRepository
from spacefit.repository.seed import seed
from spacefit.repository.staff import grant, provision
from spacefit.worker import Worker
from tests.checkout import CheckoutStand
from tests.partner import CrmStand, hook, mailbox_server
from tests.partner import serve as partner_service
from tests.support import isolated
from tests.vision_lab import drawing, models
from training.corpus import Template, render
from training.documents import pdf_bytes


def trace_booking(db: Database, partner: CrmStand) -> dict:
    assert len(partner.calls) == 2 and partner.calls[0] == partner.calls[1]
    assert len(partner.leads) == len(partner.receipts) == 1
    packet = partner.calls[0]
    with db.transaction() as conn:
        row = conn.execute(
            """SELECT a.sha256,r.version,r.lane,r.id AS recognition,r.layer_hash,r.summary,
            c.controls,c.rule_version,c.corrected,p.body->'calibration' AS scale,
            p.body->'rooms' AS rooms,p.body->'doors' AS doors,p.body->'toleranceMm' AS tolerance,
            p.id AS plan,b.revision,s.query->>'catalogRevision' AS catalog,s.query->'route' AS route,
            l.body AS layout,l.versions,l.id AS calculation,v.id AS lead,v.unit_id AS unit,
            v.crm_id,e.id AS event, e.delivered_at IS NOT NULL AS delivered,j.attempt
            FROM leads v JOIN layouts l ON (l.org,l.project,l.id)=(v.org,v.project,v.layout_id)
            JOIN searches s ON (s.org,s.project,s.id)=(l.org,l.project,l.search_id)
            JOIN plan_revisions p ON (p.org,p.project,p.id)=(l.org,l.plan_project,l.plan_id)
            JOIN plan_checks c ON (c.org,c.project,c.plan_id)=(p.org,p.project,p.id)
            JOIN recognitions r ON (r.org,r.project,r.id)=(p.org,p.project,c.recognition_id)
            JOIN assets a ON (a.org,a.project,a.id)=(r.org,r.project,r.asset_id)
            JOIN catalog_publications b ON (b.org,b.plan_id)=(p.org,p.id)
            JOIN lead_events d ON (d.org,d.lead_id,d.revision)=(v.org,v.id,v.revision)
            JOIN events e ON (e.org,e.id)=(d.org,d.event_id)
            JOIN jobs j ON j.id=d.job WHERE v.org='north' AND v.id=%s""",
            (packet["leadId"],),
        ).fetchone()
    assert row and row["delivered"] and row["event"] == packet["eventId"]
    assert row["calculation"] == packet["layoutId"] and row["plan"] == packet["planId"]
    assert row["unit"] == packet["unitId"] and row["revision"] == row["catalog"]
    assert row["crm_id"] == partner.receipts[row["event"]]["appointmentId"]
    assert row["attempt"] == 2 and len(row["controls"]["marks"]) == 2
    return row


def serve(
    db: Database,
    sock: socket.socket,
    settings: Settings,
    mail,
    checkout: CheckoutStand,
    partner: CrmStand,
) -> None:
    if "--empty" in sys.argv:
        provision(db, "north", "Новый каталог")
    else:
        seed(db, 1)
    account = PgAccounts(db)
    email = "catalogue@example.com"
    info = PgIdentity(db).guest("north", token_urlsafe(32))
    token = token_urlsafe(32)
    account.issue(info, token, email)
    account.exchange(token, token_urlsafe(32))
    with db.transaction() as conn:
        actor = grant(conn, "north", email, "admin")
    secret = pyotp.random_base32()
    os.environ["SPACEFIT_ENROLLMENT_KEY"] = Fernet.generate_key().decode()
    os.environ["SPACEFIT_TOTP_KEYS"] = json.dumps({"north/" + actor: secret})
    stop = Event()
    worker = Worker(db, settings)
    background = Thread(
        target=worker.serve,
        args=(("search", "import", "resync", "crm", "extract"), stop),
        daemon=True,
    )
    server = uvicorn.Server(
        uvicorn.Config(application(db, settings), access_log=False, log_level="error")
    )
    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    background.start()
    thread.start()
    try:
        until = time.monotonic() + 8
        while not server.started and time.monotonic() < until and thread.is_alive():
            time.sleep(0.01)
        if not server.started:
            raise RuntimeError("Не удалось запустить API")
        guest = PgIdentity(db).guest("north", token_urlsafe(32))
        link = token_urlsafe(32)
        account.issue(guest, link, email)
        print(json.dumps({"origin": settings.origin, "link": link}), flush=True)
        for command in sys.stdin:
            if command.strip() in ("shadow", "canary"):
                sample, _ = drawing("catalog", command.strip() == "canary")
                print(b64encode(sample).decode(), flush=True)
            if command.strip() == "interrupt":
                partner.connection_lost = True
                print("interrupt", flush=True)
            if command.strip() == "trace":
                print(json.dumps(trace_booking(db, partner)), flush=True)
            if command.strip() == "paid":
                identifier = next(iter(checkout.received))
                response = checkout.event(identifier)
                with httpx.Client(base_url=settings.origin, trust_env=False) as client:
                    for _ in range(2):
                        hook(
                            client, "/api/v1/hooks/payment/north/store", checkout.signing, response
                        ).raise_for_status()
                print("paid", flush=True)
            if command.strip() == "plan":
                scope = Scope(org="north", project=info.projects[0].id, actor=actor)
                pdf = pdf_bytes(render(Template(450, 340, 50, False, 1), "pdf", 0, 91))
                PgAssets(db).register(
                    scope,
                    Asset(
                        id="drawing",
                        size=len(pdf),
                        sha256=sha256(pdf).hexdigest(),
                        mime="application/pdf",
                        pages=((500, 400),),
                    ),
                )
                plan = room_plan(revision="personal").model_copy(update={"title": "Комната из PDF"})
                PgPlanRepository(db).append(scope, plan, None, asset_id="drawing", page=0)
                print("plan", flush=True)
            if command.strip() == "login":
                print(re.search(r"#login=([\w-]+)", mail.messages[-1])[1], flush=True)
            if command.strip() == "contact":
                print(re.search(r"Код ([0-9]{6})", mail.messages[-1])[1], flush=True)
            if re.fullmatch(r"factor [A-Z2-7]{32}", command.strip()):
                if time.time() % 30 > 27:
                    time.sleep(30.1 - time.time() % 30)
                print(pyotp.TOTP(command.split()[1]).now(), flush=True)
            if command.strip() == "expire":
                with db.transaction() as conn:
                    conn.execute("UPDATE sessions SET elevated_until=NULL WHERE actor=%s", (actor,))
                    conn.execute("UPDATE org_roles SET last_factor=NULL WHERE actor=%s", (actor,))
                print("expired", flush=True)
            if command.strip() == "code":
                if time.time() % 30 > 27:
                    time.sleep(30.1 - time.time() % 30)
                print(pyotp.TOTP(secret).now(), flush=True)
    finally:
        server.should_exit = True
        stop.set()
        thread.join(5)
        background.join(5)


def main() -> None:
    base = os.environ["SPACEFIT_TEST_DSN"]
    storage = {}
    if "--models" in sys.argv or "--storage" in sys.argv:
        storage = {
            "SPACEFIT_S3_" + key: os.environ["SPACEFIT_S3_" + key]
            for key in ("ENDPOINT", "ACCESS", "SECRET")
        }
        storage["SPACEFIT_S3_BUCKET"] = os.environ["SPACEFIT_BROWSER_BUCKET"]
    for key in list(os.environ):
        if key.startswith("SPACEFIT_"):
            del os.environ[key]
    with isolated(base) as dsn, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        settings = Settings(dsn, f"http://127.0.0.1:{sock.getsockname()[1]}", "north")
        migrate(dsn)
        db = Database(dsn)
        try:
            partner = CrmStand()
            checkout = CheckoutStand()
            with (
                models(db, storage, recognition="--models" in sys.argv),
                partner_service(partner) as address,
                mailbox_server() as (mail, port),
                partner_service(checkout) as provider,
            ):
                os.environ.update(
                    SPACEFIT_CRM_PROFILES=partner.profile(address),
                    SPACEFIT_PAYMENT_PROFILES=checkout.profile(provider),
                    SPACEFIT_CONTACT_KEY=token_urlsafe(34),
                    SPACEFIT_SMTP_HOST="127.0.0.1",
                    SPACEFIT_SMTP_PORT=str(port),
                    SPACEFIT_SMTP_TLS="0",
                )
                serve(db, sock, settings, mail, checkout, partner)
        finally:
            db.close()


if __name__ == "__main__":
    main()
