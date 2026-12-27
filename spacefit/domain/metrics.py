from datetime import date, datetime
from typing import Literal

from spacefit.domain.model import Identifier, Value
from spacefit.domain.quality import Source

BOUNDS = (10, 25, 50, 100, 200, 500, 1000, 2500, 5000, 10000, 30000, 60000, 120000)


class Endpoint(Value):
    operation: str
    requests: int
    client_errors: int
    server_errors: int
    p95_upper_ms: int | None


class Queue(Value):
    kind: str
    pending: int
    running: int
    scheduled: int
    age_seconds: int
    failed: int
    finished: int
    workers: int
    delay_p95_ms: int | None


class Incident(Value):
    id: Identifier
    kind: Literal["purge", "withdraw", "recheck"]
    failed_at: datetime
    code: str


class FirstCard(Value):
    requests: int
    answered: int
    on_time: int
    p95_ms: int | None


class ModelStats(Value):
    source: Source
    version: str
    lane: str
    inputs: int
    failed: int
    warnings: int
    p95_ms: int | None
    reviewed: int
    corrected: int
    reference_count: int
    reference_warnings: int
    width_px: float | None
    reference_width_px: float | None


class Cost(Value):
    period: date
    inputs: int
    operating: int
    received: int


class Monitor(Value):
    measured_at: datetime
    queue: tuple[Queue, ...]
    endpoints: tuple[Endpoint, ...]
    searches: FirstCard
    models: tuple[ModelStats, ...]
    incidents: tuple[Incident, ...]
    alert_crm: int
    statement: Cost | None
    signals: tuple[str, ...] = ()


def signals(report: Monitor) -> tuple[str, ...]:
    messages = []
    requests = sum(row.requests for row in report.endpoints)
    unavailable = sum(row.server_errors for row in report.endpoints)
    if requests and unavailable * 1000 > requests:
        messages.append("За сутки доля ответов 5xx выше 0,1%. Сверьте внешние пробы.")
    if report.searches.p95_ms and report.searches.p95_ms > 5000:
        messages.append("На 95-м процентиле первая проверенная схема ждёт больше 5 секунд.")
    if report.alert_crm:
        messages.append("Есть недоставленные изменения. Откройте раздел продаж.")
    if report.incidents:
        messages.append("Нужен повтор удаления данных, отзыва заявки или проверки плана.")
    for queue in report.queue:
        if not queue.workers and (queue.pending or queue.running):
            messages.append(
                f"Нет сигнала обработчика {queue.kind} больше 45 секунд или он ещё не запускался."
            )
        limit = 5 if queue.kind == "search" else 60
        if queue.age_seconds > limit:
            messages.append(f"Очередь {queue.kind} ждёт больше {limit} с.")
    for model in report.models:
        label = f"{model.version} · {model.source} · {model.lane}"
        if model.inputs >= 20 and model.failed * 20 > model.inputs:
            messages.append(label + " · отказов больше 5%.")
        if min(model.inputs, model.reference_count) >= 20:
            change = (
                model.warnings / model.inputs - model.reference_warnings / model.reference_count
            )
            if change > 0.1 + 1e-10:
                messages.append(label + " · доля предупреждений выросла более чем на 10 п. п.")
            if (
                model.width_px
                and model.reference_width_px
                and abs(model.width_px / model.reference_width_px - 1) > 0.2 + 1e-10
            ):
                messages.append(label + " · средняя ширина входа изменилась более чем на 20%.")
    return tuple(messages)
