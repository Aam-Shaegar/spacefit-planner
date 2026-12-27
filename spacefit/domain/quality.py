from math import dist, exp, fsum, lgamma, log, log1p
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, model_validator

from spacefit.domain.model import Identifier, Length, Point, Status, Value

Source = Literal["pdf", "scan", "photo"]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[str, Field(pattern=r"^[a-zA-Z0-9._-]{1,100}$")]


class Opening(Value):
    wall: Identifier
    kind: Literal["door", "window"]
    center_mm: Point


class HiddenControl(Value):
    axis: Literal["x", "y"]
    actual_mm: Length
    estimated_mm: Length

    @property
    def accurate(self) -> bool:
        return 100 * abs(self.estimated_mm - self.actual_mm) <= self.actual_mm


class Finding(Value):
    group: Digest
    reference: Digest
    input: Digest
    prediction: Digest
    source: Source
    truth: tuple[Opening, ...] = Field(max_length=128)
    proposed: tuple[Opening, ...] = Field(max_length=128)
    hidden: tuple[HiddenControl, ...] | None = Field(max_length=16)
    suitable: StrictBool
    status: Status
    confirmed: StrictBool | None

    @model_validator(mode="after")
    def independent(self) -> Self:
        if (self.status == Status.VERIFIED) != (self.confirmed is not None):
            raise ValueError("Нужен обмер каждого подтверждения и только для него")
        if self.confirmed and not self.suitable:
            raise ValueError("Эталон и обмер противоречат друг другу")
        if self.hidden is not None and {mark.axis for mark in self.hidden} != {"x", "y"}:
            raise ValueError("Приложите отложенные размеры по двум осям")
        return self


class QualityBatch(Value):
    version: Version
    artifact: Digest
    protocol: Digest
    synthetic: StrictBool
    findings: tuple[Finding, ...] = Field(min_length=1, max_length=5000)

    @model_validator(mode="after")
    def unique(self) -> Self:
        for field in ("group", "input", "reference"):
            if len({getattr(row, field) for row in self.findings}) != len(self.findings):
                raise ValueError("Нужен один обмер на каждую независимую группу")
        if sum(len(r.truth) + len(r.proposed) for r in self.findings) > 40000:
            raise ValueError("Слишком много проёмов в одной выборке")
        return self


class Quality(Value):
    source: Source
    plans: int
    openings: int
    proposed: int
    matches: int
    opening_f1: float | None
    scaled: int
    scale_accuracy: float | None
    confirmations: int
    false_confirmations: int
    upper95: float | None
    suitable: int
    found: int
    recall: float | None
    passed: bool


def match(truth: tuple[Opening, ...], proposed: tuple[Opening, ...]) -> int:
    edges = [
        [
            i
            for i, item in enumerate(truth)
            if guess.kind == item.kind
            and guess.wall == item.wall
            and dist(guess.center_mm, item.center_mm) <= 50
        ]
        for guess in proposed
    ]
    used: dict[int, int] = {}

    def pair(index: int, seen: set[int]) -> bool:
        for target in edges[index]:
            if target in seen:
                continue
            seen.add(target)
            if target not in used or pair(used[target], seen):
                used[target] = index
                return True
        return False

    return sum(pair(key, set()) for key in range(len(edges)))


def upper_limit(errors: int, count: int) -> float | None:
    if not 0 <= errors <= count:
        raise ValueError("Проверьте число ошибок")
    if not count:
        return None
    if errors == count:
        return 1.0
    values = [lgamma(count + 1) - lgamma(k + 1) - lgamma(count - k + 1) for k in range(errors + 1)]
    low, high = 0.0, 1.0
    for _ in range(52):
        p = (low + high) / 2
        success, failure = log(p), log1p(-p)
        cdf = fsum(
            exp(coefficient + k * success + (count - k) * failure)
            for k, coefficient in enumerate(values)
        )
        if cdf > 0.05:
            low = p
        else:
            high = p
    return high


def summarize(source: Source, rows: list[Finding]) -> Quality:
    openings = sum(len(row.truth) for row in rows)
    proposed = sum(len(row.proposed) for row in rows)
    matches = sum(match(row.truth, row.proposed) for row in rows)
    f1 = 2 * matches / (openings + proposed) if openings + proposed else None
    scales = [all(mark.accurate for mark in row.hidden) for row in rows if row.hidden]
    accuracy = sum(scales) / len(scales) if scales else None
    count = sum(row.confirmed is not None for row in rows)
    errors = sum(row.confirmed is False for row in rows)
    upper = upper_limit(errors, count)
    suitable = sum(row.suitable for row in rows)
    found = sum(row.confirmed is True for row in rows)
    recall = found / suitable if suitable else None
    passed = (
        f1 is not None
        and f1 >= 0.95
        and accuracy is not None
        and accuracy >= 0.95
        and count >= 300
        and upper is not None
        and upper <= 0.01
        and recall is not None
        and recall >= 0.85
    )
    return Quality(
        source=source,
        plans=len(rows),
        openings=openings,
        proposed=proposed,
        matches=matches,
        opening_f1=f1,
        scaled=len(scales),
        scale_accuracy=accuracy,
        confirmations=count,
        false_confirmations=errors,
        upper95=upper,
        suitable=suitable,
        found=found,
        recall=recall,
        passed=passed,
    )


def evaluate(batch: QualityBatch) -> tuple[Quality, ...]:
    groups: dict[Source, list[Finding]] = {}
    for row in batch.findings:
        groups.setdefault(row.source, []).append(row)
    return tuple(summarize(key, groups[key]) for key in sorted(groups))
