"""Business-hours arithmetic: fixed cases (DST, holidays, weekends) and algebraic properties."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from assetflow.modules.sla.engine import (
    BusinessCalendar,
    CalendarError,
    add_business_seconds,
    business_seconds_between,
    new_clock,
    pause,
    reprioritise,
    resume,
    start,
    stop,
)

H = 3600
OFFICE = ((time(9), time(17)),)
WEEKDAYS = dict.fromkeys(range(5), OFFICE)


def calendar(tz: str = "UTC", holidays: frozenset[date] = frozenset()) -> BusinessCalendar:
    return BusinessCalendar(ZoneInfo(tz), WEEKDAYS, holidays)


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def test_inside_hours_just_adds() -> None:
    assert add_business_seconds(utc(2026, 3, 2, 10), 2 * H, calendar()) == utc(2026, 3, 2, 12)


def test_rolls_over_the_end_of_the_day() -> None:
    # Monday 16:00 + 2h = 1h Monday + 1h Tuesday morning
    assert add_business_seconds(utc(2026, 3, 2, 16), 2 * H, calendar()) == utc(2026, 3, 3, 10)


def test_skips_the_weekend() -> None:
    # Friday 16:00 + 2h lands Monday 10:00
    assert add_business_seconds(utc(2026, 3, 6, 16), 2 * H, calendar()) == utc(2026, 3, 9, 10)


def test_starting_outside_hours_waits_for_the_next_opening() -> None:
    assert add_business_seconds(utc(2026, 3, 7, 12), H, calendar()) == utc(2026, 3, 9, 10)  # Sat
    assert add_business_seconds(utc(2026, 3, 2, 6), H, calendar()) == utc(2026, 3, 2, 10)


def test_holidays_are_skipped() -> None:
    cal = calendar(holidays=frozenset({date(2026, 3, 3)}))
    assert add_business_seconds(utc(2026, 3, 2, 16), 2 * H, cal) == utc(2026, 3, 4, 10)


def test_timezone_shifts_the_working_window() -> None:
    cal = calendar("Asia/Colombo")  # UTC+5:30, so 09:00 local is 03:30 UTC
    assert add_business_seconds(utc(2026, 3, 2, 0), H, cal) == utc(2026, 3, 2, 4, 30)


def test_dst_changeover_uses_wall_clock_hours() -> None:
    cal = calendar("America/New_York")
    # US DST began Sunday 2026-03-08; Monday 09:00 local is 13:00 UTC, Friday's is 14:00 UTC.
    assert add_business_seconds(utc(2026, 3, 6, 22), H, cal) == utc(2026, 3, 9, 14)


def test_an_empty_calendar_is_an_error() -> None:
    with pytest.raises(CalendarError):
        add_business_seconds(utc(2026, 3, 2), H, BusinessCalendar(ZoneInfo("UTC"), {}, frozenset()))


def test_invalid_intervals_are_rejected() -> None:
    with pytest.raises(CalendarError):
        BusinessCalendar(ZoneInfo("UTC"), {0: ((time(10), time(9)),)}, frozenset())
    with pytest.raises(CalendarError):
        BusinessCalendar(
            ZoneInfo("UTC"), {0: ((time(9), time(12)), (time(11), time(13)))}, frozenset()
        )


def test_naive_datetimes_are_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        add_business_seconds(datetime(2026, 3, 2, 10), H, calendar())


moments = st.datetimes(
    min_value=datetime(2026, 1, 1), max_value=datetime(2027, 12, 31), timezones=st.just(UTC)
)
spans = st.integers(min_value=0, max_value=200 * H)
zones = st.sampled_from(["UTC", "Asia/Colombo", "America/New_York", "Europe/London"])
holiday_sets = st.frozensets(
    st.dates(min_value=date(2026, 1, 1), max_value=date(2028, 6, 1)), max_size=6
)


@settings(max_examples=150, deadline=None)
@given(moments, spans, zones, holiday_sets)
def test_between_inverts_add(
    start_at: datetime, n: int, tz: str, holidays: frozenset[date]
) -> None:
    cal = calendar(tz, holidays)
    assert business_seconds_between(start_at, add_business_seconds(start_at, n, cal), cal) == n


@settings(max_examples=150, deadline=None)
@given(moments, spans, spans, zones, holiday_sets)
def test_add_is_additive(t: datetime, a: int, b: int, tz: str, holidays: frozenset[date]) -> None:
    cal = calendar(tz, holidays)
    assert add_business_seconds(add_business_seconds(t, a, cal), b, cal) == add_business_seconds(
        t, a + b, cal
    )


@settings(max_examples=150, deadline=None)
@given(moments, spans, st.integers(min_value=1, max_value=50 * H), zones)
def test_add_is_monotonic_and_lands_in_working_time(
    t: datetime, a: int, extra: int, tz: str
) -> None:
    cal = calendar(tz)
    first = add_business_seconds(t, a, cal)
    later = add_business_seconds(t, a + extra, cal)
    assert later > first
    # A positive amount always ends inside (or at the end of) a working interval.
    local = later - timedelta(microseconds=1)
    day = local.astimezone(cal.tz).date()
    assert any(s <= local < e for s, e in cal.intervals_on(day))


@settings(max_examples=100, deadline=None)
@given(moments, moments)
def test_between_is_additive_over_a_split_point(a: datetime, b: datetime) -> None:
    lo, hi = sorted((a.replace(microsecond=0), b.replace(microsecond=0)))
    mid = lo + timedelta(seconds=int((hi - lo).total_seconds()) // 2)
    cal = calendar()
    assert business_seconds_between(lo, mid, cal) + business_seconds_between(
        mid, hi, cal
    ) == business_seconds_between(lo, hi, cal)


def test_pause_resume_with_no_time_between_keeps_the_due_date() -> None:
    cal = calendar()
    now = utc(2026, 3, 2, 10)
    running = start(new_clock(4 * H), now, cal)
    again = resume(pause(running, now, cal), now, cal)
    assert again.due_at == running.due_at


def test_pause_outside_working_time_does_not_consume_anything() -> None:
    cal = calendar()
    running = start(new_clock(4 * H), utc(2026, 3, 6, 16), cal)  # Friday 16:00, 1h used by 17:00
    paused = pause(running, utc(2026, 3, 6, 17), cal)
    assert paused.remaining_seconds == 3 * H
    resumed = resume(paused, utc(2026, 3, 9, 3), cal)  # Monday before opening
    assert resumed.due_at == utc(2026, 3, 9, 12)  # 09:00 + 3h


def test_pausing_stops_the_due_date_and_resuming_moves_it() -> None:
    cal = calendar()
    running = start(new_clock(4 * H), utc(2026, 3, 2, 9), cal)
    assert running.due_at == utc(2026, 3, 2, 13)
    paused = pause(running, utc(2026, 3, 2, 11), cal)
    assert paused.due_at is None
    assert paused.remaining_seconds == 2 * H
    assert resume(paused, utc(2026, 3, 3, 9), cal).due_at == utc(2026, 3, 3, 11)


def test_stopping_after_the_due_date_records_a_breach_at_the_due_date() -> None:
    cal = calendar()
    running = start(new_clock(H), utc(2026, 3, 2, 9), cal)
    late = stop(running, utc(2026, 3, 2, 12), cal)
    assert late.state == "stopped"
    assert late.breached_at == utc(2026, 3, 2, 10)
    on_time = stop(running, utc(2026, 3, 2, 9, 30), cal)
    assert on_time.breached_at is None
    assert on_time.remaining_seconds == H // 2


def test_reopening_a_stopped_clock_resumes_with_what_was_left() -> None:
    cal = calendar()
    running = start(new_clock(4 * H), utc(2026, 3, 2, 9), cal)
    stopped = stop(running, utc(2026, 3, 2, 10), cal)
    reopened = resume(stopped, utc(2026, 3, 3, 9), cal)
    assert reopened.state == "running"
    assert reopened.due_at == utc(2026, 3, 3, 12)


def test_reprioritising_scales_the_remaining_time_proportionally() -> None:
    cal = calendar()
    running = start(new_clock(8 * H), utc(2026, 3, 2, 9), cal)  # 8h target
    changed = reprioritise(running, 4 * H, utc(2026, 3, 2, 13), cal)  # 4h left of 8 -> 2h of 4
    assert changed.target_seconds == 4 * H
    assert changed.remaining_seconds == 2 * H
    assert changed.due_at == utc(2026, 3, 2, 15)
