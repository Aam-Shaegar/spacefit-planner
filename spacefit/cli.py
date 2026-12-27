import argparse
import signal
from threading import Event

import uvicorn

from spacefit.bootstrap import application
from spacefit.config import Settings
from spacefit.repository.db import Database, migrate
from spacefit.repository.seed import seed
from spacefit.runtime import read_secrets
from spacefit.worker import Worker


def main() -> None:
    parser = argparse.ArgumentParser(prog="spacefit")
    parser.add_argument("action", choices=("migrate", "seed", "api", "worker"))
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=51880, type=int)
    parser.add_argument("--kinds", default="search,export,purge,extract,import,resync,crm")
    args = parser.parse_args()
    read_secrets(args.action)
    settings = Settings.load()
    if args.action == "migrate":
        print(migrate(settings.dsn))
        return
    db = Database(settings.dsn, max(8, settings.workers + 2))
    try:
        if args.action == "seed":
            if settings.environment != "development":
                parser.error("Синтетический каталог доступен только в development")
            seed(db, args.count)
        elif args.action == "api":
            uvicorn.run(
                application(db, settings),
                host=args.host,
                port=args.port,
                access_log=False,
                proxy_headers=bool(settings.trusted_proxies),
                forwarded_allow_ips=",".join(settings.trusted_proxies),
            )
        elif args.action == "worker":
            stop = Event()
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            Worker(db, settings).serve(tuple(args.kinds.split(",")), stop)
    finally:
        db.close()


if __name__ == "__main__":
    main()
