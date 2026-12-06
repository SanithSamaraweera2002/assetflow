"""Queries for asset tables. All run inside a tenant-bound transaction (RLS)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select, text, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.modules.assets.domain import AssetState, AssetTagTakenError, AssetType
from assetflow.modules.assets.persistence import Asset, AssetStateHistory, Assignment

_TAG_INDEX = "ux_assets_tenant_id_lower_tag"


class AssetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        type_: AssetType,
        tag: str,
        name: str,
        serial: str | None,
        purchase_date: date,
        purchase_cost: Decimal,
        salvage_value: Decimal,
        useful_life_months: int,
        warranty_end: date | None,
        license_seats: int | None,
    ) -> Asset:
        asset = Asset(
            tenant_id=tenant_id,
            type=type_,
            tag=tag,
            name=name,
            serial=serial,
            purchase_date=purchase_date,
            purchase_cost=purchase_cost,
            salvage_value=salvage_value,
            useful_life_months=useful_life_months,
            warranty_end=warranty_end,
            license_seats=license_seats,
        )
        self._session.add(asset)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if _TAG_INDEX in str(exc.orig):
                raise AssetTagTakenError from exc
            raise
        await self._session.refresh(asset)
        return asset

    async def get(self, asset_id: UUID) -> Asset | None:
        return await self._session.get(Asset, asset_id)

    async def get_for_update(self, asset_id: UUID) -> Asset | None:
        result = await self._session.execute(
            select(Asset)
            .where(Asset.id == asset_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def holder_of(self, asset_id: UUID) -> UUID | None:
        result = await self._session.execute(
            select(Assignment.user_id).where(
                Assignment.asset_id == asset_id, Assignment.returned_at.is_(None)
            )
        )
        return result.scalar_one_or_none()

    async def update_fields(
        self, asset_id: UUID, expected_version: int, changes: dict[str, object]
    ) -> Asset | None:
        result = await self._session.execute(
            update(Asset)
            .where(Asset.id == asset_id, Asset.version == expected_version)
            .values(**changes, version=Asset.version + 1, updated_at=text("now()"))
            .returning(Asset)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def set_state(
        self, asset_id: UUID, to_state: AssetState, *, disposed_at: datetime | None
    ) -> Asset:
        values: dict[str, object] = {"state": to_state}
        if disposed_at is not None:
            values["disposed_at"] = disposed_at
        result = await self._session.execute(
            update(Asset)
            .where(Asset.id == asset_id)
            .values(**values, version=Asset.version + 1, updated_at=text("now()"))
            .returning(Asset)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()

    async def list_page(
        self,
        *,
        descending: bool,
        after: tuple[datetime, UUID] | None,
        limit: int,
        state: AssetState | None,
        type_: AssetType | None,
    ) -> list[tuple[Asset, UUID | None]]:
        stmt = select(Asset, Assignment.user_id).outerjoin(
            Assignment, (Assignment.asset_id == Asset.id) & Assignment.returned_at.is_(None)
        )
        if state is not None:
            stmt = stmt.where(Asset.state == state)
        if type_ is not None:
            stmt = stmt.where(Asset.type == type_)
        key = tuple_(Asset.created_at, Asset.id)
        if after is not None:
            stmt = stmt.where(key < after if descending else key > after)
        order = (
            (Asset.created_at.desc(), Asset.id.desc())
            if descending
            else (Asset.created_at, Asset.id)
        )
        result = await self._session.execute(stmt.order_by(*order).limit(limit))
        return [(row[0], row[1]) for row in result.all()]

    async def list_held_by(self, user_id: UUID, limit: int) -> list[tuple[Asset, UUID | None]]:
        result = await self._session.execute(
            select(Asset, Assignment.user_id)
            .join(Assignment, Assignment.asset_id == Asset.id)
            .where(Assignment.user_id == user_id, Assignment.returned_at.is_(None))
            .order_by(Assignment.assigned_at.desc(), Asset.id)
            .limit(limit)
        )
        return [(row[0], row[1]) for row in result.all()]

    async def add_history(
        self,
        *,
        tenant_id: UUID,
        asset_id: UUID,
        from_state: AssetState | None,
        to_state: AssetState,
        actor_id: UUID,
        reason: str | None,
    ) -> None:
        self._session.add(
            AssetStateHistory(
                tenant_id=tenant_id,
                asset_id=asset_id,
                from_state=from_state,
                to_state=to_state,
                actor_id=actor_id,
                reason=reason,
            )
        )
        await self._session.flush()

    async def list_history(
        self, asset_id: UUID, *, after: tuple[datetime, UUID] | None, limit: int
    ) -> list[AssetStateHistory]:
        stmt = select(AssetStateHistory).where(AssetStateHistory.asset_id == asset_id)
        if after is not None:
            stmt = stmt.where(tuple_(AssetStateHistory.occurred_at, AssetStateHistory.id) < after)
        result = await self._session.execute(
            stmt.order_by(AssetStateHistory.occurred_at.desc(), AssetStateHistory.id.desc()).limit(
                limit
            )
        )
        return list(result.scalars())

    async def add_assignment(
        self, *, tenant_id: UUID, asset_id: UUID, user_id: UUID, assigned_by: UUID, now: datetime
    ) -> Assignment:
        assignment = Assignment(
            tenant_id=tenant_id,
            asset_id=asset_id,
            user_id=user_id,
            assigned_by=assigned_by,
            assigned_at=now,
        )
        self._session.add(assignment)
        await self._session.flush()
        return assignment

    async def close_open_assignment(self, asset_id: UUID, now: datetime) -> bool:
        result = await self._session.execute(
            update(Assignment)
            .where(Assignment.asset_id == asset_id, Assignment.returned_at.is_(None))
            .values(returned_at=now)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def list_assignments(
        self, asset_id: UUID, *, after: tuple[datetime, UUID] | None, limit: int
    ) -> list[Assignment]:
        stmt = select(Assignment).where(Assignment.asset_id == asset_id)
        if after is not None:
            stmt = stmt.where(tuple_(Assignment.assigned_at, Assignment.id) < after)
        result = await self._session.execute(
            stmt.order_by(Assignment.assigned_at.desc(), Assignment.id.desc()).limit(limit)
        )
        return list(result.scalars())
