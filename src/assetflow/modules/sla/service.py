"""SLA use cases: calendars, policies, and the per-ticket clocks the tickets module drives."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.modules.sla import engine
from assetflow.modules.sla.engine import BusinessCalendar, CalendarError, Clock
from assetflow.platform import outbox
from assetflow.platform.db.uow import UowFactory

type Clock_ = Callable[[], datetime]
type BriefProvider = Callable[[AsyncSession, UUID], Awaitable[dict[str, Any]]]

PRIORITIES = ("critical", "high", "medium", "low")
DEFAULT_POLICY_MINUTES = {  # business minutes: (first response, resolution)
    "critical": (15, 240),
    "high": (60, 480),
    "medium": (240, 960),
    "low": (480, 2400),
}
DEFAULT_WEEKLY = {day: [["09:00", "17:00"]] for day in ("mon", "tue", "wed", "thu", "fri")}
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TARGETS = ("response", "resolution")


class ClockView(BaseModel):
    target: Literal["response", "resolution"]
    state: Literal["pending", "running", "paused", "stopped"]
    due_at: datetime | None
    remaining_seconds: int
    breached_at: datetime | None


class CalendarView(BaseModel):
    tz: str
    weekly_hours: dict[str, list[list[str]]]
    holidays: list[tuple[date, str]]
    version: int


class PolicyView(BaseModel):
    priority: Literal["critical", "high", "medium", "low"]
    response_minutes: int
    resolution_minutes: int


@dataclass(frozen=True, slots=True)
class Breach:
    target: str
    due_at: datetime


def parse_calendar(
    tz: str, weekly_hours: dict[str, list[list[str]]], holidays: frozenset[date]
) -> BusinessCalendar:
    """Build a calendar from its stored/JSON form; raises CalendarError for anything invalid."""
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise CalendarError(f"unknown time zone: {tz}") from exc
    weekly: dict[int, tuple[tuple[time, time], ...]] = {}
    for name, intervals in weekly_hours.items():
        if name not in _DAYS:
            raise CalendarError(f"unknown weekday: {name}")
        try:
            weekly[_DAYS.index(name)] = tuple(
                (time.fromisoformat(start), time.fromisoformat(end)) for start, end in intervals
            )
        except (ValueError, TypeError) as exc:
            raise CalendarError('intervals must be ["HH:MM", "HH:MM"] pairs') from exc
    calendar = BusinessCalendar(zone, weekly, holidays)
    if not calendar.has_working_time:
        raise CalendarError("the calendar needs at least one working interval")
    return calendar


class SlaService:
    def __init__(
        self, *, uow_factory: UowFactory, clock: Clock_ = lambda: datetime.now(UTC)
    ) -> None:
        self._uow = uow_factory
        self._clock = clock

    # ---- configuration ------------------------------------------------------------------

    async def _ensure_defaults(self, session: AsyncSession, tenant_id: UUID) -> None:
        await session.execute(
            text(
                "INSERT INTO business_calendars (tenant_id, tz, weekly_hours) "
                "VALUES (:t, 'UTC', CAST(:w AS jsonb)) ON CONFLICT DO NOTHING"
            ),
            {"t": tenant_id, "w": _dumps(DEFAULT_WEEKLY)},
        )
        for priority, (response, resolution) in DEFAULT_POLICY_MINUTES.items():
            await session.execute(
                text(
                    "INSERT INTO sla_policies (tenant_id, priority, response_minutes, "
                    "resolution_minutes) VALUES (:t, CAST(:p AS ticket_priority), :r, :s) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"t": tenant_id, "p": priority, "r": response, "s": resolution},
            )

    async def _load(
        self, session: AsyncSession, tenant_id: UUID
    ) -> tuple[BusinessCalendar, dict[str, tuple[int, int]]]:
        await self._ensure_defaults(session, tenant_id)
        view = await self._calendar_view(session)
        calendar = parse_calendar(
            view.tz, view.weekly_hours, frozenset(day for day, _ in view.holidays)
        )
        rows = await session.execute(
            text(
                "SELECT priority::text AS p, response_minutes, resolution_minutes FROM sla_policies"
            )
        )
        return calendar, {r.p: (r.response_minutes * 60, r.resolution_minutes * 60) for r in rows}

    async def _calendar_view(self, session: AsyncSession) -> CalendarView:
        cal = (
            await session.execute(
                text("SELECT tz, weekly_hours::text AS w, version FROM business_calendars")
            )
        ).one()
        days = (await session.execute(text("SELECT day, name FROM holidays ORDER BY day"))).all()
        return CalendarView(
            tz=cal.tz,
            weekly_hours=_loads(cal.w),
            holidays=[(d.day, d.name) for d in days],
            version=cal.version,
        )

    async def get_calendar(self, tenant_id: UUID) -> CalendarView:
        async with self._uow(tenant_id) as uow:
            await self._ensure_defaults(uow.session, tenant_id)
            return await self._calendar_view(uow.session)

    async def put_calendar(
        self,
        tenant_id: UUID,
        *,
        tz: str,
        weekly_hours: dict[str, list[list[str]]],
        holidays: list[tuple[date, str]],
    ) -> CalendarView:
        parse_calendar(tz, weekly_hours, frozenset(day for day, _ in holidays))  # validates
        async with self._uow(tenant_id) as uow:
            session = uow.session
            await self._ensure_defaults(session, tenant_id)
            await session.execute(
                text(
                    "UPDATE business_calendars SET tz = :tz, weekly_hours = CAST(:w AS jsonb), "
                    "version = version + 1, updated_at = now()"
                ),
                {"tz": tz, "w": _dumps(weekly_hours)},
            )
            await session.execute(text("DELETE FROM holidays"))
            for day, name in holidays:
                await session.execute(
                    text("INSERT INTO holidays (tenant_id, day, name) VALUES (:t, :d, :n)"),
                    {"t": tenant_id, "d": day, "n": name},
                )
            return await self._calendar_view(session)

    async def get_policies(self, tenant_id: UUID) -> list[PolicyView]:
        async with self._uow(tenant_id) as uow:
            await self._ensure_defaults(uow.session, tenant_id)
            return await self._policies(uow.session)

    async def _policies(self, session: AsyncSession) -> list[PolicyView]:
        rows = await session.execute(
            text(
                "SELECT priority::text AS priority, response_minutes, resolution_minutes "
                "FROM sla_policies"
            )
        )
        by_name = {r.priority: r for r in rows}
        return [
            PolicyView(
                priority=p,  # type: ignore[arg-type]
                response_minutes=by_name[p].response_minutes,
                resolution_minutes=by_name[p].resolution_minutes,
            )
            for p in PRIORITIES
        ]

    async def put_policies(self, tenant_id: UUID, policies: list[PolicyView]) -> list[PolicyView]:
        if {p.priority for p in policies} != set(PRIORITIES) or len(policies) != len(PRIORITIES):
            raise CalendarError("provide exactly one policy per priority")
        async with self._uow(tenant_id) as uow:
            await self._ensure_defaults(uow.session, tenant_id)
            for policy in policies:
                await uow.session.execute(
                    text(
                        "UPDATE sla_policies SET response_minutes = :r, resolution_minutes = :s "
                        "WHERE priority = CAST(:p AS ticket_priority)"
                    ),
                    {
                        "r": policy.response_minutes,
                        "s": policy.resolution_minutes,
                        "p": policy.priority,
                    },
                )
            return await self._policies(uow.session)

    # ---- clocks (called by the tickets module inside its own transaction) ----------------

    async def on_ticket_created(
        self, session: AsyncSession, tenant_id: UUID, ticket_id: UUID, priority: str
    ) -> None:
        calendar, policies = await self._load(session, tenant_id)
        now = self._clock()
        response_s, resolution_s = policies[priority]
        started = engine.start(engine.new_clock(response_s), now, calendar)
        await self._insert(session, tenant_id, ticket_id, "response", started)
        await self._insert(
            session, tenant_id, ticket_id, "resolution", engine.new_clock(resolution_s)
        )

    async def on_state_change(
        self,
        session: AsyncSession,
        tenant_id: UUID,
        ticket_id: UUID,
        from_state: str,
        to_state: str,
    ) -> list[Breach]:
        calendar, _ = await self._load(session, tenant_id)
        now = self._clock()
        breaches: list[Breach] = []
        if to_state == "triaged":
            breaches += await self._apply(
                session, ticket_id, "response", engine.stop, now, calendar
            )
            breaches += await self._apply(
                session, ticket_id, "resolution", engine.start, now, calendar
            )
        elif to_state == "waiting":
            breaches += await self._apply(
                session, ticket_id, "resolution", engine.pause, now, calendar
            )
        elif to_state == "in_progress" and from_state in ("waiting", "resolved"):
            breaches += await self._apply(
                session, ticket_id, "resolution", engine.resume, now, calendar
            )
        elif to_state == "resolved":
            breaches += await self._apply(
                session, ticket_id, "resolution", engine.stop, now, calendar
            )
        elif to_state == "closed" and from_state in ("new", "triaged"):
            for target in _TARGETS:
                breaches += await self._apply(
                    session, ticket_id, target, engine.stop, now, calendar
                )
        return breaches

    async def on_first_response(
        self, session: AsyncSession, tenant_id: UUID, ticket_id: UUID
    ) -> list[Breach]:
        calendar, _ = await self._load(session, tenant_id)
        return await self._apply(
            session, ticket_id, "response", engine.stop, self._clock(), calendar
        )

    async def on_priority_changed(
        self, session: AsyncSession, tenant_id: UUID, ticket_id: UUID, priority: str
    ) -> None:
        calendar, policies = await self._load(session, tenant_id)
        now = self._clock()
        for target, new_target in zip(_TARGETS, policies[priority], strict=True):

            def rescale(
                c: Clock, n: datetime, cal: BusinessCalendar, goal: int = new_target
            ) -> Clock:
                return engine.reprioritise(c, goal, n, cal)

            await self._apply(session, ticket_id, target, rescale, now, calendar)

    async def clocks_for(
        self, session: AsyncSession, ticket_ids: list[UUID]
    ) -> dict[UUID, list[ClockView]]:
        if not ticket_ids:
            return {}
        rows = await session.execute(
            text(
                "SELECT ticket_id, target::text AS target, state::text AS state, due_at, "
                "remaining_seconds, breached_at FROM sla_clocks WHERE ticket_id = ANY(:ids) "
                "ORDER BY target DESC"
            ),
            {"ids": ticket_ids},
        )
        out: dict[UUID, list[ClockView]] = {}
        for r in rows:
            out.setdefault(r.ticket_id, []).append(
                ClockView(
                    target=r.target,
                    state=r.state,
                    due_at=r.due_at,
                    remaining_seconds=r.remaining_seconds,
                    breached_at=r.breached_at,
                )
            )
        return out

    # ---- breach sweep (worker) ------------------------------------------------------------

    async def sweep(self, brief: BriefProvider, limit: int = 100) -> int:
        """Mark overdue running clocks as breached and announce each breach once."""
        async with self._uow(None) as uow:
            due = (
                await uow.session.execute(
                    text("SELECT id, tenant_id FROM af_sla_due_clocks(:n)"), {"n": limit}
                )
            ).all()
        marked = 0
        for row in due:
            async with self._uow(row.tenant_id) as uow:
                hit = (
                    await uow.session.execute(
                        text(
                            "UPDATE sla_clocks SET breached_at = due_at WHERE id = :id "
                            "AND state = 'running' AND breached_at IS NULL AND due_at < now() "
                            "RETURNING ticket_id, target::text AS target, due_at"
                        ),
                        {"id": row.id},
                    )
                ).first()
                if hit is None:
                    continue
                await self._announce(
                    uow.session, row.tenant_id, hit.ticket_id, Breach(hit.target, hit.due_at), brief
                )
                marked += 1
        return marked

    async def announce_breaches(
        self,
        session: AsyncSession,
        tenant_id: UUID,
        ticket_id: UUID,
        breaches: list[Breach],
        brief: BriefProvider,
    ) -> None:
        for breach in breaches:
            await self._announce(session, tenant_id, ticket_id, breach, brief)

    @staticmethod
    async def _announce(
        session: AsyncSession,
        tenant_id: UUID,
        ticket_id: UUID,
        breach: Breach,
        brief: BriefProvider,
    ) -> None:
        payload = await brief(session, ticket_id)
        await outbox.enqueue(
            session,
            tenant_id=tenant_id,
            aggregate_type="ticket",
            aggregate_id=ticket_id,
            type_="sla.breached",
            payload={**payload, "target": breach.target, "due_at": breach.due_at.isoformat()},
        )

    # ---- persistence helpers ----------------------------------------------------------------

    @staticmethod
    async def _insert(
        session: AsyncSession, tenant_id: UUID, ticket_id: UUID, target: str, clock: Clock
    ) -> None:
        await session.execute(
            text(
                "INSERT INTO sla_clocks (tenant_id, ticket_id, target, state, target_seconds, "
                "remaining_seconds, due_at, last_resumed_at, breached_at) VALUES (:t, :k, "
                "CAST(:target AS sla_target), CAST(:state AS sla_clock_state), :ts, :rs, :due, "
                ":resumed, :breached)"
            ),
            {
                "t": tenant_id,
                "k": ticket_id,
                "target": target,
                "state": clock.state,
                "ts": clock.target_seconds,
                "rs": clock.remaining_seconds,
                "due": clock.due_at,
                "resumed": clock.last_resumed_at,
                "breached": clock.breached_at,
            },
        )

    @staticmethod
    async def _apply(  # noqa: PLR0917
        session: AsyncSession,
        ticket_id: UUID,
        target: str,
        step: Callable[[Clock, datetime, BusinessCalendar], Clock],
        now: datetime,
        calendar: BusinessCalendar,
    ) -> list[Breach]:
        row = (
            await session.execute(
                text(
                    "SELECT id, state::text AS state, target_seconds, remaining_seconds, due_at, "
                    "last_resumed_at, breached_at FROM sla_clocks WHERE ticket_id = :k "
                    "AND target = CAST(:target AS sla_target) FOR UPDATE"
                ),
                {"k": ticket_id, "target": target},
            )
        ).first()
        if row is None:
            return []
        before = Clock(
            state=row.state,
            target_seconds=row.target_seconds,
            remaining_seconds=row.remaining_seconds,
            due_at=row.due_at,
            last_resumed_at=row.last_resumed_at,
            breached_at=row.breached_at,
        )
        after = step(before, now, calendar)
        if after == before:
            return []
        await session.execute(
            text(
                "UPDATE sla_clocks SET state = CAST(:state AS sla_clock_state), "
                "target_seconds = :ts, remaining_seconds = :rs, due_at = :due, "
                "last_resumed_at = :resumed, breached_at = :breached WHERE id = :id"
            ),
            {
                "id": row.id,
                "state": after.state,
                "ts": after.target_seconds,
                "rs": after.remaining_seconds,
                "due": after.due_at,
                "resumed": after.last_resumed_at,
                "breached": after.breached_at,
            },
        )
        newly_breached = before.breached_at is None and after.breached_at is not None
        return [Breach(target, after.breached_at)] if newly_breached and after.breached_at else []


def _dumps(value: Any) -> str:
    return json.dumps(value)


def _loads(raw: str) -> Any:
    return json.loads(raw)
