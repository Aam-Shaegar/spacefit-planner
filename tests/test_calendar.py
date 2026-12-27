from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from spacefit.domain.calendar import Booking


def test_edges_weekdays_odd_offsets_and_notice():
    now = datetime(2027, 1, 1, 0, 15, tzinfo=UTC)
    schedule = Booking(weekdays=(5,), opens=420, closes=510, days_ahead=7, notice_minutes=60)
    zone = ZoneInfo("Asia/Kathmandu")
    start = now + timedelta(hours=1)
    assert schedule.free(zone, now, {start}) == (
        start + timedelta(minutes=30),
        start + timedelta(minutes=60),
    )
    assert schedule.accepts(start, zone, now)
    assert not schedule.accepts(start + timedelta(seconds=1), zone, now)
    assert not schedule.accepts(start + timedelta(days=7), zone, now)
    assert not schedule.accepts(start + timedelta(minutes=90), zone, now)


def test_dst_skips_missing_and_repeated_local_intervals():
    zone = ZoneInfo("Europe/Berlin")
    rules = Booking(opens=60, closes=240, days_ahead=1)
    for now in [datetime(2026, 3, 28, 21, tzinfo=UTC), datetime(2026, 10, 24, 20, tzinfo=UTC)]:
        free = rules.free(zone, now, set())
        local = [instant.astimezone(zone) for instant in free]
        assert local and len(set(local)) == len(local)
        assert all(rules.accepts(moment, zone, now) for moment in free)
        assert all(moment.fold == 0 for moment in local)
        if now.month == 3:
            assert all(moment.hour != 2 for moment in local)
        else:
            assert not rules.accepts(datetime(2026, 10, 25, 1, tzinfo=UTC), zone, now)


def test_moved_office_excludes_partially_overlapping_shows_across_offsets():
    now = datetime(2027, 1, 1, 0, 15, tzinfo=UTC)
    rules = Booking(internal=True, capacity=2, weekdays=(5,), opens=420, closes=510, days_ahead=7)
    zone = ZoneInfo("Asia/Kathmandu")
    start = now + timedelta(hours=1)
    occupied = {start - timedelta(minutes=15): 1, start + timedelta(minutes=15): 1}
    assert rules.free(zone, now, occupied) == (
        start + timedelta(minutes=30),
        start + timedelta(minutes=60),
    )
    assert rules.free(zone, now, {start: 2}) == (
        start + timedelta(minutes=30),
        start + timedelta(minutes=60),
    )
    assert rules.free(zone, now, {start + timedelta(minutes=15)}) == (
        start + timedelta(minutes=60),
    )
