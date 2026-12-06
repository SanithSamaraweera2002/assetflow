"""Business-hours arithmetic and SLA clock transitions (pure: no I/O, UTC in and out)."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

MAX_HORIZON_DAYS = 3660  # ten years of calendar days before we give up looking for working time

type Interval = tuple[time, time]


class CalendarError(ValueError):
    """The calendar is invalid or has no working time to count against."""


@dataclass(frozen=True, slots=True)
class BusinessCalendar:
    tz: ZoneInfo
    weekly: Mapping[int, tuple[Interval, ...]]  # 0 = Monday
    holidays: frozenset[date]

    def __post_init__(self) -> None:
        for day, intervals in self.weekly.items():
            if not 0 <= day <= 6:
                raise CalendarError(f"weekday out of range: {day}")
            previous_end: time | None = None
            for start, end in intervals:
                if start >= end:
                    raise CalendarError("an interval must end after it starts")
                if previous_end is not None and start < previous_end:
                    raise CalendarError("intervals must be sorted and must not overlap")
                previous_end = end

    @property
    def has_working_time(self) -> bool:
        return any(self.weekly.values())

    def intervals_on(self, day: date) -> list[tuple[datetime, datetime]]:
        """Working intervals of a local calendar day, as UTC instants (DST-safe)."""
        if day in self.holidays:
            return []
        out: list[tuple[datetime, datetime]] = []
        for start, end in self.weekly.get(day.weekday(), ()):
            begin = datetime.combine(day, start, tzinfo=self.tz).astimezone(UTC)
            finish = datetime.combine(day, end, tzinfo=self.tz).astimezone(UTC)
            if finish > begin:
                out.append((begin, finish))
        return out


def _require_aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("datetimes must be timezone-aware")
    return moment.astimezone(UTC)


def add_business_seconds(start: datetime, seconds: int, calendar: BusinessCalendar) -> datetime:
    """The instant at which `seconds` of working time have elapsed after `start`."""
    if seconds < 0:
        raise ValueError("seconds must be >= 0")
    start = _require_aware(start)
    if seconds == 0:
        return start
    if not calendar.has_working_time:
        raise CalendarError("the calendar has no working hours")
    remaining = seconds
    day = start.astimezone(calendar.tz).date()
    for _ in range(MAX_HORIZON_DAYS):
        for opens, end in calendar.intervals_on(day):
            begin = max(opens, start)
            if end <= begin:
                continue
            length = int((end - begin).total_seconds())
            if remaining <= length:
                return begin + timedelta(seconds=remaining)
            remaining -= length
        day += timedelta(days=1)
    raise CalendarError("no working time found within the horizon")


def business_seconds_between(a: datetime, b: datetime, calendar: BusinessCalendar) -> int:
    """Working seconds in the half-open span [a, b)."""
    a, b = _require_aware(a), _require_aware(b)
    if b <= a:
        return 0
    total = 0
    day = a.astimezone(calendar.tz).date() - timedelta(days=1)  # a local day can start before a
    last = b.astimezone(calendar.tz).date()
    while day <= last:
        for begin, end in calendar.intervals_on(day):
            overlap = min(end, b) - max(begin, a)
            if overlap > timedelta(0):
                total += int(overlap.total_seconds())
        day += timedelta(days=1)
    return total


type ClockState = Literal["pending", "running", "paused", "stopped"]


@dataclass(frozen=True, slots=True)
class Clock:
    """One SLA target of one ticket. `remaining_seconds` is the working time still allowed."""

    state: ClockState
    target_seconds: int
    remaining_seconds: int
    due_at: datetime | None = None
    last_resumed_at: datetime | None = None
    breached_at: datetime | None = None


def new_clock(target_seconds: int) -> Clock:
    return Clock("pending", target_seconds, target_seconds)


def _consumed(clock: Clock, now: datetime, calendar: BusinessCalendar) -> int:
    if clock.state != "running" or clock.last_resumed_at is None:
        return 0
    return business_seconds_between(clock.last_resumed_at, now, calendar)


def _remaining_now(clock: Clock, now: datetime, calendar: BusinessCalendar) -> int:
    return max(0, clock.remaining_seconds - _consumed(clock, now, calendar))


def start(clock: Clock, now: datetime, calendar: BusinessCalendar) -> Clock:
    """pending -> running."""
    if clock.state != "pending":
        return clock
    return replace(
        clock,
        state="running",
        due_at=add_business_seconds(now, clock.remaining_seconds, calendar),
        last_resumed_at=now,
    )


def pause(clock: Clock, now: datetime, calendar: BusinessCalendar) -> Clock:
    """running -> paused, keeping what is left; no due date while paused."""
    if clock.state != "running":
        return clock
    return replace(
        clock,
        state="paused",
        remaining_seconds=_remaining_now(clock, now, calendar),
        due_at=None,
        last_resumed_at=None,
    )


def resume(clock: Clock, now: datetime, calendar: BusinessCalendar) -> Clock:
    """paused or stopped -> running (leaving `waiting`, or reopening a resolved ticket)."""
    if clock.state not in ("paused", "stopped"):
        return clock
    return replace(
        clock,
        state="running",
        due_at=add_business_seconds(now, clock.remaining_seconds, calendar),
        last_resumed_at=now,
    )


def stop(clock: Clock, now: datetime, calendar: BusinessCalendar) -> Clock:
    """Target met (or ticket cancelled). A running clock past its due time is breached."""
    if clock.state in ("pending", "stopped"):
        return replace(clock, state="stopped")
    breached = clock.breached_at
    if clock.state == "running" and clock.due_at is not None and now > clock.due_at:
        breached = breached or clock.due_at
    return replace(
        clock,
        state="stopped",
        remaining_seconds=_remaining_now(clock, now, calendar),
        due_at=None,
        last_resumed_at=None,
        breached_at=breached,
    )


def reprioritise(
    clock: Clock, new_target_seconds: int, now: datetime, calendar: BusinessCalendar
) -> Clock:
    """Priority changed: scale what is left in proportion to the new target (never below 0)."""
    if clock.target_seconds == new_target_seconds:
        return clock
    if clock.state == "stopped":
        return replace(clock, target_seconds=new_target_seconds)
    left = _remaining_now(clock, now, calendar)
    scaled = round(left * new_target_seconds / clock.target_seconds) if clock.target_seconds else 0
    updated = replace(clock, target_seconds=new_target_seconds, remaining_seconds=scaled)
    if clock.state == "running":
        return replace(
            updated,
            due_at=add_business_seconds(now, scaled, calendar),
            last_resumed_at=now,
        )
    return updated


def is_overdue(clock: Clock, now: datetime) -> bool:
    return (
        clock.state == "running"
        and clock.breached_at is None
        and clock.due_at is not None
        and now > clock.due_at
    )
