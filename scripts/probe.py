import argparse
import json
import math
import time
from calendar import monthrange
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx

CADENCE = 30


def check(origin: str) -> dict:
    target = urlsplit(origin)
    if (
        not target.hostname
        or target.username
        or target.password
        or target.query
        or target.fragment
        or target.path.rstrip("/")
    ):
        raise ValueError("Укажите только адрес сайта")
    if target.scheme != "https" and not (
        target.scheme == "http" and target.hostname in {"localhost", "127.0.0.1"}
    ):
        raise ValueError("Для внешнего стенда требуется HTTPS")
    measured = datetime.now(UTC)
    start = time.monotonic()
    status = 0
    ready = False
    try:
        with httpx.stream(
            "GET",
            origin.rstrip("/") + "/health/ready",
            timeout=httpx.Timeout(4, connect=2),
            trust_env=False,
            follow_redirects=False,
        ) as response:
            status = response.status_code
            if status == 200:
                data = bytearray()
                for part in response.iter_bytes(chunk_size=512):
                    if len(data) + len(part) > 4096 or time.monotonic() - start > 5:
                        raise ValueError("Изменился формат ответа")
                    data.extend(part)
                ready = json.loads(data) == {"ready": True}
    except (httpx.HTTPError, ValueError):
        ready = False
    duration = round(1000 * (time.monotonic() - start), 3)
    return {
        "at": measured.isoformat(),
        "status": status,
        "elapsedMs": duration,
        "ok": ready and duration <= 5000,
    }


def summarize(log: Path, month: str, now: datetime) -> dict:
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    end = start + timedelta(days=monthrange(start.year, start.month)[1])
    intervals = max(0, int((min(now, end) - start).total_seconds() // CADENCE))
    states: dict[int, bool] = {}
    latencies = []
    with log.open(encoding="utf-8") as source:
        for line in source:
            data = json.loads(line)
            at = datetime.fromisoformat(data["at"])
            slot = int((at - start).total_seconds() // CADENCE)
            if not 0 <= slot < intervals:
                continue
            if (
                type(data["ok"]) is not bool
                or not math.isfinite(data["elapsedMs"])
                or data["elapsedMs"] < 0
            ):
                raise ValueError("Повреждён журнал наблюдений")
            states[slot] = states.get(slot, True) and data["ok"]
            if data["ok"]:
                latencies.append(data["elapsedMs"])
    success = sum(states.values())
    observed = len(states)
    missing = intervals - observed
    complete = now >= end and missing == 0
    latencies.sort()
    return {
        "monthUtc": month,
        "intervalSeconds": CADENCE,
        "expected": intervals,
        "success": success,
        "failed": observed - success,
        "missing": missing,
        "availabilityObserved": success / observed if observed else None,
        "lowerBound": success / intervals if intervals else None,
        "p95Ms": latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None,
        "complete": complete,
        "passed": success * 1000 >= intervals * 999 if complete else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True, type=Path)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--month")
    selector.add_argument("--origin")
    parser.add_argument("--count", type=int, default=1)
    args = parser.parse_args()
    if args.month:
        result = summarize(args.log, args.month, datetime.now(UTC))
        print(json.dumps(result, indent=2))
        if result["passed"] is False:
            raise SystemExit(1)
        if not result["complete"]:
            raise SystemExit(2)
        return
    if args.count < 0:
        parser.error("Число проб не может быть отрицательным")
    current = 0
    failed = False
    next_at = time.monotonic()
    with args.log.open("a", encoding="utf-8") as output:
        while not args.count or current < args.count:
            if current:
                time.sleep(max(0, next_at - time.monotonic()))
            row = check(args.origin)
            failed = failed or not row["ok"]
            text = json.dumps(row)
            print(text, flush=True)
            print(text, file=output, flush=True)
            current += 1
            next_at += CADENCE
            if next_at < time.monotonic():
                next_at = time.monotonic() + CADENCE
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
