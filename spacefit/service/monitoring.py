import logging
from collections import Counter
from threading import Lock
from time import time
from typing import Protocol
from uuid import uuid4

from spacefit.domain.metrics import BOUNDS, Monitor, signals
from spacefit.domain.search import Scope

Bucket = tuple[str, str, int, int, int]


class Meter(Protocol):
    def record(self, batch: str, rows: dict[Bucket, int]) -> None: ...
    def dashboard(self, scope: Scope) -> Monitor: ...
    def retry(self, scope: Scope, job: str) -> None: ...


class Telemetry:
    def __init__(self, meter: Meter):
        self.meter = meter
        self.lock = Lock()
        self.writing = Lock()
        self.samples: Counter[Bucket] = Counter()
        self.last: tuple[str, dict[Bucket, int]] | None = None

    def observe(self, org: str, operation: str, status: int, elapsed_ms: float) -> None:
        bound = next((x for x in BOUNDS if elapsed_ms <= x), BOUNDS[-1] + 1)
        key = (org, operation, status // 100, bound, int(time()) // 60)
        with self.lock:
            if key not in self.samples and len(self.samples) >= 8192:
                logging.error("metrics=capacity")
                return
            self.samples[key] += 1

    def flush(self) -> None:
        with self.writing:
            for _ in range(2):
                if not self.last:
                    with self.lock:
                        if not self.samples:
                            return
                        self.last = (uuid4().hex, self.samples)
                        self.samples = Counter()
                try:
                    self.meter.record(*self.last)
                except Exception as error:
                    logging.error("metrics=%s", type(error).__name__)
                    return
                self.last = None

    def dashboard(self, scope: Scope) -> Monitor:
        self.flush()
        report = self.meter.dashboard(scope)
        return report.model_copy(update={"signals": signals(report)})
