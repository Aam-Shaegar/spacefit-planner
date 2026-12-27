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
from spacefit.repository.staff import grant
from spacefit.worker import Worker
from tests.checkout import CheckoutStand
from tests.partner import CrmStand, hook, mailbox_server
from tests.partner import serve as partner_service
from tests.support import isolated
from tests.vision_lab import drawing, models
from training.corpus import Template, render
from training.documents import pdf_bytes


def serve(
    db: Database, sock: socket.socket, settings: Settings, mail, checkout: CheckoutStand
) -> None:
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
    if "--models" in sys.argv:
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
                models(db, storage),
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
                serve(db, sock, settings, mail, checkout)
        finally:
            db.close()


if __name__ == "__main__":
    main()
