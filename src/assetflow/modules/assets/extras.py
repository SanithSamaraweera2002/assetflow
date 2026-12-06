"""Maintenance records (repairs, servicing, inspections) and licence seat assignment."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from assetflow.modules.assets.domain import AssetState, AssetType, check_transition
from assetflow.modules.assets.repository import AssetRepository
from assetflow.modules.audit.api import record as audit
from assetflow.modules.identity.api import NotFoundError
from assetflow.platform.db.uow import UnitOfWork, UowFactory

Kind = Literal["repair", "maintenance", "inspection"]
Outcome = Literal["repaired", "unrepairable"]


class MaintenanceOpenError(Exception):
    """The asset already has an open maintenance record."""


class MaintenanceClosedError(Exception):
    """The record was already closed."""


class MaintenanceNotAllowedError(Exception):
    """The asset's state does not allow this maintenance (e.g. retired, or a licence)."""


class NotALicenseError(Exception):
    """Seats exist only on licences."""


class NoFreeSeatError(Exception):
    """Every seat of the licence is taken."""


class SeatAlreadyHeldError(Exception):
    """The person already holds a seat of this licence."""


class SeatUserError(Exception):
    """The person does not exist in this tenant or is deactivated."""


class MaintenanceView(BaseModel):
    id: UUID
    asset_id: UUID
    kind: Kind
    description: str
    outcome: str | None
    cost: Decimal | None
    opened_by: UUID
    opened_at: datetime
    closed_by: UUID | None
    closed_at: datetime | None


class SeatView(BaseModel):
    id: UUID
    user_id: UUID
    assigned_by: UUID
    assigned_at: datetime


class SeatsView(BaseModel):
    asset_id: UUID
    total: int
    used: int
    holders: list[SeatView]


@dataclass(frozen=True, slots=True)
class MaintenanceClose:
    outcome: Outcome | None
    notes: str | None
    cost: Decimal | None


_OPEN_STATES = {AssetState.IN_STOCK, AssetState.ASSIGNED, AssetState.IN_REPAIR}


def _m(row: Any) -> MaintenanceView:
    return MaintenanceView(
        id=row.id,
        asset_id=row.asset_id,
        kind=row.kind,
        description=row.description,
        outcome=row.outcome,
        cost=row.cost,
        opened_by=row.opened_by,
        opened_at=row.opened_at,
        closed_by=row.closed_by,
        closed_at=row.closed_at,
    )


class MaintenanceService:
    def __init__(self, *, uow_factory: UowFactory) -> None:
        self._uow = uow_factory

    @staticmethod
    async def _lock_asset(uow: UnitOfWork, asset_id: UUID) -> Any:
        asset = await AssetRepository(uow.session).get_for_update(asset_id)
        if asset is None:
            raise NotFoundError
        return asset

    async def _move(
        self,
        uow: UnitOfWork,
        *,
        tenant_id: UUID,
        actor_id: UUID,
        asset: Any,
        to: AssetState,
        reason: str,
    ) -> None:
        before: AssetState = asset.state
        check_transition(before, to)
        repo = AssetRepository(uow.session)
        now = datetime.now(UTC)
        if before is AssetState.ASSIGNED:
            await repo.close_open_assignment(asset.id, now)
        await repo.set_state(asset.id, to, disposed_at=None)
        await repo.add_history(
            tenant_id=tenant_id,
            asset_id=asset.id,
            from_state=before,
            to_state=to,
            actor_id=actor_id,
            reason=reason,
        )
        await audit(
            uow.session,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="asset.transitioned",
            resource_type="asset",
            resource_id=asset.id,
            details={"from": before.value, "to": to.value, "reason": reason},
        )

    async def open(
        self, tenant_id: UUID, actor_id: UUID, asset_id: UUID, *, kind: Kind, description: str
    ) -> MaintenanceView:
        async with self._uow(tenant_id) as uow:
            asset = await self._lock_asset(uow, asset_id)
            if asset.type is AssetType.LICENSE or asset.state not in _OPEN_STATES:
                raise MaintenanceNotAllowedError
            if kind == "repair" and asset.state is not AssetState.IN_REPAIR:
                await self._move(
                    uow,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    asset=asset,
                    to=AssetState.IN_REPAIR,
                    reason=f"repair: {description}"[:500],
                )
            try:
                async with uow.session.begin_nested():
                    row = (
                        await uow.session.execute(
                            text(
                                "INSERT INTO maintenance_records (tenant_id, asset_id, kind, "
                                "description, opened_by) VALUES (:t, :a, CAST(:k AS "
                                "maintenance_kind), :d, :u) RETURNING id, asset_id, "
                                "kind::text AS kind, description, outcome, cost, opened_by, "
                                "opened_at, closed_by, closed_at"
                            ),
                            {
                                "t": tenant_id,
                                "a": asset_id,
                                "k": kind,
                                "d": description,
                                "u": actor_id,
                            },
                        )
                    ).one()
            except IntegrityError as exc:
                raise MaintenanceOpenError from exc
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="maintenance.opened",
                resource_type="asset",
                resource_id=asset_id,
                details={"record_id": str(row.id), "kind": kind},
            )
            return _m(row)

    async def close(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        asset_id: UUID,
        record_id: UUID,
        data: MaintenanceClose,
    ) -> MaintenanceView:
        async with self._uow(tenant_id) as uow:
            asset = await self._lock_asset(uow, asset_id)
            current = (
                await uow.session.execute(
                    text(
                        "SELECT kind::text AS kind, closed_at FROM maintenance_records "
                        "WHERE id = :i AND asset_id = :a FOR UPDATE"
                    ),
                    {"i": record_id, "a": asset_id},
                )
            ).one_or_none()
            if current is None:
                raise NotFoundError
            if current.closed_at is not None:
                raise MaintenanceClosedError
            if current.kind == "repair" and asset.state is AssetState.IN_REPAIR:
                broken = data.outcome == "unrepairable"
                await self._move(
                    uow,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    asset=asset,
                    to=AssetState.RETIRED if broken else AssetState.IN_STOCK,
                    reason="repair closed: " + ("unrepairable" if broken else "repaired"),
                )
            row = (
                await uow.session.execute(
                    text(
                        "UPDATE maintenance_records SET closed_at = now(), closed_by = :u, "
                        "outcome = :o, cost = :c WHERE id = :i "
                        "RETURNING id, asset_id, kind::text AS kind, description, outcome, cost, "
                        "opened_by, opened_at, closed_by, closed_at"
                    ),
                    {
                        "u": actor_id,
                        "o": data.notes or data.outcome,
                        "c": data.cost,
                        "i": record_id,
                    },
                )
            ).one()
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="maintenance.closed",
                resource_type="asset",
                resource_id=asset_id,
                details={"record_id": str(record_id), "outcome": data.outcome},
            )
            return _m(row)

    async def list(self, tenant_id: UUID, asset_id: UUID) -> list[MaintenanceView]:
        async with self._uow(tenant_id) as uow:
            await self._lock_exists(uow, asset_id)
            rows = (
                await uow.session.execute(
                    text(
                        "SELECT id, asset_id, kind::text AS kind, description, outcome, cost, "
                        "opened_by, opened_at, closed_by, closed_at FROM maintenance_records "
                        "WHERE asset_id = :a "
                        "ORDER BY opened_at DESC, id DESC LIMIT 100"
                    ),
                    {"a": asset_id},
                )
            ).all()
        return [_m(r) for r in rows]

    @staticmethod
    async def _lock_exists(uow: UnitOfWork, asset_id: UUID) -> None:
        found = (
            await uow.session.execute(text("SELECT 1 FROM assets WHERE id = :a"), {"a": asset_id})
        ).first()
        if found is None:
            raise NotFoundError


class SeatService:
    def __init__(self, *, uow_factory: UowFactory) -> None:
        self._uow = uow_factory

    @staticmethod
    async def _snapshot(uow: UnitOfWork, asset_id: UUID) -> SeatsView:
        asset = (
            await uow.session.execute(
                text("SELECT license_seats FROM assets WHERE id = :a"), {"a": asset_id}
            )
        ).one_or_none()
        if asset is None:
            raise NotFoundError
        if asset.license_seats is None:
            raise NotALicenseError
        rows = (
            await uow.session.execute(
                text(
                    "SELECT id, user_id, assigned_by, assigned_at FROM license_seats "
                    "WHERE asset_id = :a AND released_at IS NULL ORDER BY assigned_at, id"
                ),
                {"a": asset_id},
            )
        ).all()
        holders = [
            SeatView(
                id=r.id, user_id=r.user_id, assigned_by=r.assigned_by, assigned_at=r.assigned_at
            )
            for r in rows
        ]
        return SeatsView(
            asset_id=asset_id, total=asset.license_seats, used=len(holders), holders=holders
        )

    async def get(self, tenant_id: UUID, asset_id: UUID) -> SeatsView:
        async with self._uow(tenant_id) as uow:
            return await self._snapshot(uow, asset_id)

    async def assign(
        self, tenant_id: UUID, actor_id: UUID, asset_id: UUID, user_id: UUID
    ) -> SeatsView:
        async with self._uow(tenant_id) as uow:
            asset = (
                await uow.session.execute(
                    text(
                        "SELECT license_seats, state::text AS state FROM assets "
                        "WHERE id = :a FOR UPDATE"
                    ),
                    {"a": asset_id},
                )
            ).one_or_none()
            if asset is None:
                raise NotFoundError
            if asset.license_seats is None:
                raise NotALicenseError
            if asset.state != "in_stock":
                raise MaintenanceNotAllowedError
            active = (
                await uow.session.execute(
                    text("SELECT 1 FROM users WHERE id = :u AND is_active"), {"u": user_id}
                )
            ).first()
            if active is None:
                raise SeatUserError
            try:
                async with uow.session.begin_nested():
                    await uow.session.execute(
                        text(
                            "INSERT INTO license_seats (tenant_id, asset_id, user_id, assigned_by) "
                            "VALUES (:t, :a, :u, :b)"
                        ),
                        {"t": tenant_id, "a": asset_id, "u": user_id, "b": actor_id},
                    )
            except IntegrityError as exc:
                message = str(exc.orig)
                if "no free seats" in message:
                    raise NoFreeSeatError from exc
                if "ux_license_seat_open" in message:
                    raise SeatAlreadyHeldError from exc
                raise
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="license.seat_assigned",
                resource_type="asset",
                resource_id=asset_id,
                details={"user_id": str(user_id)},
            )
            return await self._snapshot(uow, asset_id)

    async def release(
        self, tenant_id: UUID, actor_id: UUID, asset_id: UUID, user_id: UUID
    ) -> SeatsView:
        async with self._uow(tenant_id) as uow:
            await self._snapshot(uow, asset_id)
            result = await uow.session.execute(
                text(
                    "UPDATE license_seats SET released_at = now() "
                    "WHERE asset_id = :a AND user_id = :u AND released_at IS NULL"
                ),
                {"a": asset_id, "u": user_id},
            )
            if result.rowcount:  # type: ignore[attr-defined]
                await audit(
                    uow.session,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    action="license.seat_released",
                    resource_type="asset",
                    resource_id=asset_id,
                    details={"user_id": str(user_id)},
                )
            return await self._snapshot(uow, asset_id)
