import argparse
import json
import os
import platform
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import httpx
import psycopg

from spacefit.example import home, passage
from spacefit.repository.db import Database, migrate
from spacefit.repository.seed import seed
from tests.support import isolated

CLIENTS = 20
TYPES = 100
TARGET_MS = 5000
REQUIRED = 19


@contextmanager
def process(env: dict[str, str], *args: str):
    child = subprocess.Popen([sys.executable, "-m", "spacefit.cli", *args], env=env)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


@contextmanager
def stand(dsn: str, workers: int, processes: int):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    env = {
        k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "LANG", "TMPDIR", "SYSTEMROOT"}
    }
    env.update(
        SPACEFIT_DATABASE_URL=dsn,
        SPACEFIT_ORIGIN=origin,
        SPACEFIT_ENV="development",
        SPACEFIT_ORG="north",
        SPACEFIT_WORKERS=str(workers),
        OPENBLAS_NUM_THREADS="1",
        VECLIB_MAXIMUM_THREADS="1",
    )
    migrate(dsn)
    database = Database(dsn)
    try:
        seed(database, TYPES)
        with database.transaction() as conn:
            record = conn.execute(
                "SELECT count(DISTINCT body->'rooms') AS n FROM plan_revisions WHERE published_at IS NOT NULL AND (body->>'checked')::boolean"
            ).fetchone()
            if not record or record["n"] != TYPES:
                raise RuntimeError("Нужны разные подготовленные типы")
    finally:
        database.close()
    with ExitStack() as stack:
        services = [
            stack.enter_context(process(env, "worker", "--kinds", "search"))
            for _ in range(processes)
        ]
        services.append(stack.enter_context(process(env, "api", "--port", str(port))))
        with httpx.Client(base_url=origin, timeout=2, trust_env=False) as http:
            deadline = time.monotonic() + 30
            while True:
                if time.monotonic() > deadline or any(
                    service.poll() is not None for service in services
                ):
                    raise RuntimeError("Нагрузочный стенд не запустился")
                try:
                    if http.get("/health/ready").is_success:
                        break
                except httpx.TransportError:
                    time.sleep(0.1)
        yield origin


def run_clients(origin: str) -> list[dict]:
    started = []
    gate = Barrier(CLIENTS, action=lambda: started.append(time.perf_counter_ns()), timeout=45)

    def visit(index: int) -> dict:
        with httpx.Client(base_url=origin + "/api/v1/", timeout=30, trust_env=False) as client:
            info = client.post("session").raise_for_status().json()
            furniture = home().model_dump(mode="json", by_alias=True)
            furniture.update(parentId=furniture["id"], id=uuid4().hex)
            furniture["items"][0]["widthMm"] = 2150 + 5 * index
            client.post("furniture", json=furniture).raise_for_status()
            body = {
                "catalogRevision": info["catalogRevision"],
                "furnitureRevision": furniture["id"],
                "route": passage().model_dump(by_alias=True),
                "preferences": [{"goal": "desks_near_window", "weight": 3}],
            }
            headers = {"Idempotency-Key": uuid4().hex}
            gate.wait()
            key = (
                client.post("searches", headers=headers, json=body).raise_for_status().json()["id"]
            )

            def elapsed():
                return (time.perf_counter_ns() - started[0]) / 1_000_000

            accepted = elapsed()
            while elapsed() < 300000:
                result = client.get("searches/" + key).raise_for_status().json()
                first = next(
                    (card for card in result["results"] if card["status"] == "verified"), None
                )
                if first:
                    shown = elapsed()
                    view = client.get("layouts/" + first["layoutId"]).raise_for_status().json()
                    if (
                        view["status"] != "verified"
                        or view["stale"]
                        or not view["trajectory"]
                        or view["clearanceMm"]["lowerBound"] < 800
                        or not view["units"]
                    ):
                        raise RuntimeError("Подтверждённая карточка не выдержала контроль")
                    return {
                        "client": index + 1,
                        "acceptedMs": round(accepted, 3),
                        "firstMs": round(shown, 3),
                        "detailsMs": round(elapsed(), 3),
                        "checked": result["checked"],
                        "widthMm": furniture["items"][0]["widthMm"],
                        "type": first["planRevision"],
                        "lowerMm": view["clearanceMm"]["lowerBound"],
                    }
                if result["state"] in {"complete", "failed", "cancelled"}:
                    raise RuntimeError("Нет ожидаемой карточки")
                time.sleep(0.1 if elapsed() < TARGET_MS else 0.5)
            raise TimeoutError("Не получена карточка за пять минут")

    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        return list(pool.map(visit, range(CLIENTS)))


def wait_complete(dsn: str) -> dict:
    deadline = time.monotonic() + 600
    with psycopg.connect(dsn, autocommit=True) as conn:
        while time.monotonic() < deadline:
            counts = conn.execute(
                """SELECT count(*),count(*) FILTER(WHERE j.state='complete' AND s.total=%s),
                count(*) FILTER(WHERE j.state IN ('failed','cancelled')),
                count(DISTINCT s.project),max(extract(epoch FROM (j.finished_at-j.created_at)))
                FROM searches s JOIN jobs j USING(org,project,id)""",
                (TYPES,),
            ).fetchone()
            if counts[2] or counts[0] > CLIENTS:
                raise RuntimeError("Нештатное завершение расчёта")
            if counts[1] == CLIENTS:
                total, verified = conn.execute(
                    "SELECT count(*),count(*) FILTER(WHERE body->>'status'='verified' AND NOT stale) FROM layouts"
                ).fetchone()
                if counts[3] != CLIENTS or total != CLIENTS * TYPES:
                    raise RuntimeError("Неполная обработка")
                return {
                    "complete": counts[1],
                    "layouts": total,
                    "verified": verified,
                    "longestSeconds": round(float(counts[4]), 3),
                }
            time.sleep(0.5)
    raise TimeoutError("Очередь не завершилась за десять минут")


def evaluate(results: list[dict]) -> dict:
    times = sorted(row["firstMs"] for row in results)
    if len(times) != CLIENTS or len({r["client"] for r in results}) != CLIENTS:
        raise ValueError("Ожидаются 20 отдельных клиентов")
    passed = sum(t <= TARGET_MS for t in times)
    return {
        "clients": CLIENTS,
        "types": TYPES,
        "targetMs": TARGET_MS,
        "withinTarget": passed,
        "p95Ms": times[REQUIRED - 1],
        "passed": passed >= REQUIRED,
        "observations": results,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 25))
    parser.add_argument("--processes", type=int, default=1, choices=range(1, 7))
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = os.environ["SPACEFIT_TEST_DSN"]
    with isolated(base) as dsn, stand(dsn, args.workers, args.processes) as origin:
        start = datetime.now(UTC)
        if args.browser:
            raw = subprocess.check_output(
                ["node", "tests/load.mjs", origin, str(CLIENTS)], cwd="web", timeout=300
            )
            results = json.loads(raw)
        else:
            results = run_clients(origin)
        report = evaluate(results)
        report.update(
            startedAt=start.isoformat(),
            protocol="browser" if args.browser else "http",
            processes=args.processes,
            workersPerProcess=args.workers,
            platform=platform.system(),
            machine=platform.machine(),
        )
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print({k: v for k, v in report.items() if k != "observations"}, flush=True)
        report.update(wait_complete(dsn))
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print({k: v for k, v in report.items() if k != "observations"}, flush=True)
        if not report["passed"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
