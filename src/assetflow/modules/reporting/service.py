"""Read-only reports: live aggregates over RLS-protected source tables (ADR-0014).

Every query runs in a tenant-bound transaction, so a report can only ever see its tenant's rows.
Money is `Decimal` end to end; nothing here writes.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text

from assetflow.platform.db.uow import UowFactory

CENT = Decimal("0.01")


class StateCount(BaseModel):
    type: str
    state: str
    count: int


class VolumePoint(BaseModel):
    day: date
    created: int
    resolved: int


class SlaRow(BaseModel):
    priority: str
    target: str
    total: int
    breached: int
    breach_rate: float


class MttrRow(BaseModel):
    priority: str
    resolved: int
    wall_clock_seconds: float
    business_seconds: float | None


class WarrantyBucket(BaseModel):
    month: date
    count: int


class WarrantyForecast(BaseModel):
    as_of: date
    expired: int
    upcoming: list[WarrantyBucket]


class DepreciationRow(BaseModel):
    type: str
    assets: int
    cost: Decimal
    accumulated: Decimal
    book_value: Decimal


class Depreciation(BaseModel):
    as_of: date
    rows: list[DepreciationRow]
    total_cost: Decimal
    total_accumulated: Decimal
    total_book_value: Decimal


class UtilisationRow(BaseModel):
    type: str
    assigned: int
    available: int
    utilisation: float


def months_elapsed(start: date, end: date) -> int:
    """Whole months from `start` to `end` (0 if `end` is earlier)."""
    if end <= start:
        return 0
    return max((end.year - start.year) * 12 + end.month - start.month - (end.day < start.day), 0)


def book_value(cost: Decimal, salvage: Decimal, life_months: int, months: int) -> Decimal:
    """Straight line: lose (cost - salvage) / life per month, never below salvage."""
    used = min(max(months, 0), life_months)
    value = cost - (cost - salvage) * used / life_months
    return max(value, salvage).quantize(CENT, rounding=ROUND_HALF_UP)


# Same arithmetic as months_elapsed/book_value, in SQL so the database does the summing.
_MONTHS_SQL = (
    "greatest((extract(year FROM CAST(:d AS date))::int"
    " - extract(year FROM purchase_date)::int) * 12"
    " + extract(month FROM CAST(:d AS date))::int - extract(month FROM purchase_date)::int"
    " - (extract(day FROM CAST(:d AS date)) < extract(day FROM purchase_date))::int, 0)"
)


class ReportService:
    def __init__(self, *, uow_factory: UowFactory) -> None:
        self._uow = uow_factory

    async def _rows(self, tenant_id: UUID, sql: str, params: dict[str, Any] | None = None) -> Any:
        async with self._uow(tenant_id) as uow:
            return (await uow.session.execute(text(sql), params or {})).all()

    async def asset_state_counts(self, tenant_id: UUID) -> list[StateCount]:
        rows = await self._rows(
            tenant_id,
            "SELECT type::text AS type, state::text AS state, count(*)::int AS n FROM assets "
            "GROUP BY type, state ORDER BY type, state",
        )
        return [StateCount(type=r.type, state=r.state, count=r.n) for r in rows]

    async def ticket_volume(self, tenant_id: UUID, start: date, end: date) -> list[VolumePoint]:
        lo = datetime.combine(start, datetime.min.time(), UTC)
        hi = datetime.combine(end + timedelta(days=1), datetime.min.time(), UTC)
        rows = await self._rows(
            tenant_id,
            "WITH days AS (SELECT generate_series(CAST(:s AS date), CAST(:e AS date), "
            "interval '1 day')::date AS day), "
            "c AS (SELECT (created_at AT TIME ZONE 'UTC')::date AS day, count(*) AS n "
            "FROM tickets "
            "WHERE created_at >= :lo AND created_at < :hi GROUP BY 1), "
            "r AS (SELECT (resolved_at AT TIME ZONE 'UTC')::date AS day, count(*) AS n "
            "FROM tickets "
            "WHERE resolved_at >= :lo AND resolved_at < :hi GROUP BY 1) "
            "SELECT d.day, coalesce(c.n, 0)::int AS created, coalesce(r.n, 0)::int AS resolved "
            "FROM days d LEFT JOIN c USING (day) LEFT JOIN r USING (day) ORDER BY d.day",
            {"s": start, "e": end, "lo": lo, "hi": hi},
        )
        return [VolumePoint(day=r.day, created=r.created, resolved=r.resolved) for r in rows]

    async def sla(self, tenant_id: UUID) -> list[SlaRow]:
        rows = await self._rows(
            tenant_id,
            "SELECT t.priority::text AS priority, c.target::text AS target, "
            "count(*)::int AS total, "
            "count(c.breached_at)::int AS breached FROM sla_clocks c JOIN tickets t "
            "ON t.id = c.ticket_id WHERE c.state <> 'pending' "
            "GROUP BY t.priority, c.target ORDER BY t.priority, c.target",
        )
        return [
            SlaRow(
                priority=r.priority,
                target=r.target,
                total=r.total,
                breached=r.breached,
                breach_rate=round(r.breached / r.total, 4) if r.total else 0.0,
            )
            for r in rows
        ]

    async def mttr(self, tenant_id: UUID) -> list[MttrRow]:
        # actually spent, excluding `waiting`. Reprioritising after resolution skews it.
        # actually spent, excluding `waiting`. Reprioritising after resolution skews it.
        rows = await self._rows(
            tenant_id,
            "SELECT t.priority::text AS priority, count(*)::int AS n, "
            "avg(extract(epoch FROM (t.resolved_at - t.created_at)))::float8 AS wall, "
            "avg(c.target_seconds - c.remaining_seconds)::float8 AS business "
            "FROM tickets t LEFT JOIN sla_clocks c ON c.ticket_id = t.id "
            "AND c.target = 'resolution' AND c.state = 'stopped' "
            "WHERE t.resolved_at IS NOT NULL GROUP BY t.priority ORDER BY t.priority",
        )
        return [
            MttrRow(
                priority=r.priority,
                resolved=r.n,
                wall_clock_seconds=round(r.wall, 1),
                business_seconds=None if r.business is None else round(r.business, 1),
            )
            for r in rows
        ]

    async def warranty_forecast(
        self, tenant_id: UUID, as_of: date, months: int
    ) -> WarrantyForecast:
        live = "state NOT IN ('retired', 'disposed') AND warranty_end IS NOT NULL"
        expired = await self._rows(
            tenant_id,
            f"SELECT count(*)::int AS n FROM assets WHERE {live} AND warranty_end < :d",  # noqa: S608  # nosec B608
            {"d": as_of},
        )
        upcoming = await self._rows(
            tenant_id,
            "SELECT date_trunc('month', warranty_end)::date AS month, count(*)::int AS n "  # noqa: S608
            f"FROM assets WHERE {live} AND warranty_end >= :d "  # nosec B608
            "AND warranty_end < (CAST(:d AS date) + make_interval(months => :m)) "
            "GROUP BY 1 ORDER BY 1",
            {"d": as_of, "m": months},
        )
        return WarrantyForecast(
            as_of=as_of,
            expired=expired[0].n,
            upcoming=[WarrantyBucket(month=r.month, count=r.n) for r in upcoming],
        )

    async def depreciation(self, tenant_id: UUID, as_of: date) -> Depreciation:
        value = (  # nosec B608 - fixed fragments, values bound
            f"purchase_cost - (purchase_cost - salvage_value) * "
            f"least({_MONTHS_SQL}, useful_life_months) / useful_life_months"
        )
        rows = await self._rows(
            tenant_id,
            f"SELECT type::text AS type, count(*)::int AS n, sum(purchase_cost) AS cost, "  # noqa: S608  # nosec B608
            f"sum(round({value}, 2)) AS book FROM assets WHERE state <> 'disposed' "
            "AND purchase_date <= :d GROUP BY type ORDER BY type",
            {"d": as_of},
        )
        out = [
            DepreciationRow(
                type=r.type,
                assets=r.n,
                cost=r.cost,
                book_value=r.book,
                accumulated=r.cost - r.book,
            )
            for r in rows
        ]
        zero = Decimal(0)
        return Depreciation(
            as_of=as_of,
            rows=out,
            total_cost=sum((r.cost for r in out), zero),
            total_accumulated=sum((r.accumulated for r in out), zero),
            total_book_value=sum((r.book_value for r in out), zero),
        )

    async def utilisation(self, tenant_id: UUID) -> list[UtilisationRow]:
        rows = await self._rows(
            tenant_id,
            "SELECT type::text AS type, "
            "count(*) FILTER (WHERE state = 'assigned')::int AS assigned, "
            "count(*) FILTER (WHERE state = 'in_stock')::int AS available FROM assets "
            "WHERE type <> 'license' GROUP BY type ORDER BY type",
        )
        return [
            UtilisationRow(
                type=r.type,
                assigned=r.assigned,
                available=r.available,
                utilisation=round(r.assigned / (r.assigned + r.available), 4)
                if r.assigned + r.available
                else 0.0,
            )
            for r in rows
        ]
