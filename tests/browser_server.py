import json
import os
import socket
import sys
import time
from secrets import token_urlsafe
from threading import Event, Thread

import pyotp
import uvicorn

from spacefit.bootstrap import application
from spacefit.config import Settings
from spacefit.repository.accounts import PgAccounts
from spacefit.repository.db import Database, migrate
from spacefit.repository.identity import PgIdentity
from spacefit.repository.seed import seed
from spacefit.repository.staff import grant
from spacefit.worker import Worker
from tests.support import isolated


def serve(db: Database, sock: socket.socket, settings: Settings) -> None:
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
        target=worker.serve, args=(("search", "import", "resync"), stop), daemon=True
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
    for key in list(os.environ):
        if key.startswith("SPACEFIT_"):
            del os.environ[key]
    with isolated(base) as dsn, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        settings = Settings(dsn, f"http://127.0.0.1:{sock.getsockname()[1]}", "north")
        migrate(dsn)
        db = Database(dsn)
        try:
            serve(db, sock, settings)
        finally:
            db.close()


if __name__ == "__main__":
    main()
