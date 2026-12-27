from bisect import bisect_left, bisect_right
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field, model_validator

from spacefit.domain.model import Identifier, Value

INBOX = "@inbox"
Day = Annotated[int, Field(ge=1, le=7, strict=True)]


class Booking(Value):
    capacity: int | None = Field(default=None, ge=1, le=100, strict=True)
    desk: Identifier | None = None
    buyer_updates: bool = Field(default=False, strict=True)
    internal: bool = Field(default=False, strict=True)
    weekdays: tuple[Day, ...] = Field(default=(1, 2, 3, 4, 5, 6, 7), min_length=1, max_length=7)
    opens: int = Field(default=0, ge=0, le=1410, multiple_of=30, strict=True)
    closes: int = Field(default=1440, ge=30, le=1440, multiple_of=30, strict=True)
    notice_minutes: int = Field(default=10, ge=10, le=20160, strict=True)
    days_ahead: int = Field(default=60, ge=1, le=60, strict=True)
    closed_dates: tuple[date, ...] = Field(default=(), max_length=366)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.capacity is not None and not self.internal:
            raise ValueError("Ограничение загрузки офиса доступно для внутренней записи")
        if (self.desk or self.buyer_updates) and not self.internal:
            raise ValueError("Уведомления требуют внутреннего приёма заявок")
        if self.opens >= self.closes:
            raise ValueError("Закрытие должно быть позже открытия")
        if self.notice_minutes >= self.days_ahead * 1440:
            raise ValueError("Минимальный срок превышает горизонт записи")
        if len(set(self.weekdays)) != len(self.weekdays) or len(set(self.closed_dates)) != len(
            self.closed_dates
        ):
            raise ValueError("Удалите повторяющиеся дни или даты")
        return self

    def accepts(self, instant: datetime, zone: ZoneInfo, now: datetime) -> bool:
        at = instant.astimezone(UTC)
        if (
            not now + timedelta(minutes=self.notice_minutes)
            <= at
            <= now + timedelta(days=self.days_ahead)
        ):
            return False
        local = at.astimezone(zone)
        return (
            local.isoweekday() in self.weekdays
            and not local.fold
            and local.date() not in self.closed_dates
            and self.opens <= local.hour * 60 + local.minute < self.closes
            and not (local.minute % 30 or local.second or local.microsecond)
            and (at + timedelta(minutes=30)).astimezone(zone).utcoffset() == local.utcoffset()
        )

    def free(
        self, zone: ZoneInfo, now: datetime, taken: set[datetime] | dict[datetime, int]
    ) -> tuple[datetime, ...]:
        start = now.astimezone(zone).date()
        end = (now + timedelta(days=self.days_ahead)).astimezone(zone).date()
        slots = []
        ordered = sorted(taken)
        duration = timedelta(minutes=30)
        limit = self.capacity or 1
        counts = [0]
        for moment in ordered:
            counts.append(counts[-1] + (taken[moment] if isinstance(taken, dict) else limit))
        while start <= end:
            if start.isoweekday() in self.weekdays and start not in self.closed_dates:
                midnight = datetime.combine(start, time(), zone)
                for minute in range(self.opens, self.closes, 30):
                    expected = midnight + timedelta(minutes=minute)
                    instant = expected.astimezone(UTC)
                    before = bisect_right(ordered, instant - duration)
                    after = bisect_left(ordered, instant + duration)
                    if (
                        counts[after] - counts[before] < limit
                        and instant.astimezone(zone) == expected
                        and self.accepts(instant, zone, now)
                    ):
                        slots.append(instant)
            start += timedelta(days=1)
        return tuple(slots)


class Calendar(Value):
    time_zone: str
    title: str
    booking: Booking
    version: int
    channel: str | None


class Slots(Value):
    buyer_updates: bool = False
    version: int
    internal: bool
    time_zone: str
    times: tuple[AwareDatetime, ...]
