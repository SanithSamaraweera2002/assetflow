"""Asset use cases: create, edit, state transitions, assignment. One transaction per command."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, TypeAdapter

from assetflow.modules.assets.domain import (
    ASSIGNABLE_TYPES,
    AssetNotAssignableError,
    AssetState,
    AssetType,
    IllegalTransitionError,
    InvalidAssigneeError,
    check_transition,
)
from assetflow.modules.assets.persistence import Asset, AssetStateHistory, Assignment
from assetflow.modules.assets.repository import AssetRepository
from assetflow.modules.audit.api import record as audit
from assetflow.modules.identity.api import NotFoundError, StaleVersionError
from assetflow.platform import idempotency
from assetflow.platform.db.uow import UnitOfWork, UowFactory
from assetflow.platform.idempotency import IdempotencyRequest, StoredResponse
from assetflow.platform.pagination import CursorCodec, InvalidCursorError, fingerprint

type Clock = Callable[[], datetime]
type AssigneeCheck = Callable[[UUID, UUID], Awaitable[bool]]


class AssetView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    tag: str
    name: str
    type: AssetType
    state: AssetState
    serial: str | None
    purchase_date: date
    purchase_cost: Decimal
    salvage_value: Decimal
    useful_life_months: int
    warranty_end: date | None
    license_seats: int | None
    assigned_to: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime


class HistoryView(BaseModel):
    id: UUID
    from_state: AssetState | None
    to_state: AssetState
    actor_id: UUID
    reason: str | None
    occurred_at: datetime


class AssignmentView(BaseModel):
    id: UUID
    asset_id: UUID
    user_id: UUID
    assigned_by: UUID
    assigned_at: datetime
    returned_at: datetime | None


@dataclass(frozen=True, slots=True)
class Outcome:
    view: AssetView
    status_code: int
    replayed: bool


@dataclass(frozen=True, slots=True)
class NewAsset:
    type: AssetType
    tag: str
    name: str
    serial: str | None
    purchase_date: date
    purchase_cost: Decimal
    salvage_value: Decimal
    useful_life_months: int
    warranty_end: date | None
    license_seats: int | None


_VIEW = TypeAdapter(AssetView)


def to_view(asset: Asset, holder: UUID | None) -> AssetView:
    return AssetView(
        id=asset.id,
        tag=asset.tag,
        name=asset.name,
        type=asset.type,
        state=asset.state,
        serial=asset.serial,
        purchase_date=asset.purchase_date,
        purchase_cost=asset.purchase_cost,
        salvage_value=asset.salvage_value,
        useful_life_months=asset.useful_life_months,
        warranty_end=asset.warranty_end,
        license_seats=asset.license_seats,
        assigned_to=holder,
        version=asset.version,
        created_at=asset.created_at,
        updated_at=asset.updated_at,
    )


def _decode_after(
    codec: CursorCodec, cursor: str | None, query: str
) -> tuple[datetime, UUID] | None:
    if cursor is None:
        return None
    values = codec.decode(cursor, query=query)
    try:
        return datetime.fromisoformat(values[0]), UUID(values[1])
    except (IndexError, ValueError) as exc:
        raise InvalidCursorError("malformed cursor values") from exc


class AssetService:
    def __init__(
        self,
        *,
        uow_factory: UowFactory,
        cursors: CursorCodec,
        assignee_check: AssigneeCheck,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self._uow = uow_factory
        self._cursors = cursors
        self._assignee_ok = assignee_check
        self._clock = clock

    async def _run(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        idem: IdempotencyRequest | None,
        status_code: int,
        work: Callable[[UnitOfWork], Awaitable[AssetView]],
    ) -> Outcome:
        """Claim the key and do the work in one transaction; errors roll the key back too."""
        async with self._uow(tenant_id) as uow:
            if idem is not None:
                stored = await idempotency.claim(uow.session, tenant_id, actor_id, idem)
                if stored is not None:
                    return Outcome(_VIEW.validate_python(stored.body), stored.status_code, True)
            view = await work(uow)
            if idem is not None:
                body: dict[str, Any] = _VIEW.dump_python(view, mode="json")
                await idempotency.complete(
                    uow.session, tenant_id, actor_id, idem, StoredResponse(status_code, body)
                )
            return Outcome(view, status_code, False)

    async def create(
        self, tenant_id: UUID, actor_id: UUID, data: NewAsset, idem: IdempotencyRequest | None
    ) -> Outcome:
        async def work(uow: UnitOfWork) -> AssetView:
            repo = AssetRepository(uow.session)
            asset = await repo.add(
                tenant_id=tenant_id,
                type_=data.type,
                tag=data.tag,
                name=data.name,
                serial=data.serial,
                purchase_date=data.purchase_date,
                purchase_cost=data.purchase_cost,
                salvage_value=data.salvage_value,
                useful_life_months=data.useful_life_months,
                warranty_end=data.warranty_end,
                license_seats=data.license_seats,
            )
            await repo.add_history(
                tenant_id=tenant_id,
                asset_id=asset.id,
                from_state=None,
                to_state=AssetState.PROCURED,
                actor_id=actor_id,
                reason="created",
            )
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="asset.created",
                resource_type="asset",
                resource_id=asset.id,
                details={"tag": asset.tag, "type": asset.type.value},
            )
            return to_view(asset, None)

        return await self._run(tenant_id, actor_id, idem, 201, work)

    async def get(
        self, tenant_id: UUID, asset_id: UUID, *, only_if_held_by: UUID | None = None
    ) -> AssetView:
        async with self._uow(tenant_id) as uow:
            repo = AssetRepository(uow.session)
            asset = await repo.get(asset_id)
            holder = await repo.holder_of(asset_id) if asset else None
        if asset is None or (only_if_held_by is not None and holder != only_if_held_by):
            raise NotFoundError
        return to_view(asset, holder)

    async def list_assets(
        self,
        tenant_id: UUID,
        *,
        descending: bool,
        cursor: str | None,
        limit: int,
        state: AssetState | None,
        type_: AssetType | None,
    ) -> tuple[list[AssetView], str | None]:
        query = fingerprint(
            resource="assets",
            desc=descending,
            state=state.value if state else None,
            type=type_.value if type_ else None,
        )
        after = _decode_after(self._cursors, cursor, query)
        async with self._uow(tenant_id) as uow:
            rows = await AssetRepository(uow.session).list_page(
                descending=descending, after=after, limit=limit + 1, state=state, type_=type_
            )
        page, extra = rows[:limit], rows[limit:]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1][0].created_at.isoformat(), str(page[-1][0].id)]
            )
            if extra
            else None
        )
        return [to_view(a, h) for a, h in page], next_cursor

    async def list_held_by(
        self, tenant_id: UUID, user_id: UUID, limit: int = 100
    ) -> list[AssetView]:
        async with self._uow(tenant_id) as uow:
            rows = await AssetRepository(uow.session).list_held_by(user_id, limit)
        return [to_view(a, h) for a, h in rows]

    async def update(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        asset_id: UUID,
        *,
        expected_version: int,
        changes: dict[str, object],
    ) -> AssetView:
        async with self._uow(tenant_id) as uow:
            repo = AssetRepository(uow.session)
            asset = await repo.update_fields(asset_id, expected_version, changes)
            if asset is None:
                raise StaleVersionError if await repo.get(asset_id) else NotFoundError
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=actor_id,
                action="asset.updated",
                resource_type="asset",
                resource_id=asset_id,
                details={"fields": sorted(changes)},
            )
            return to_view(asset, await repo.holder_of(asset_id))

    async def transition(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        asset_id: UUID,
        *,
        to_state: AssetState,
        reason: str | None,
        expected_version: int,
        idem: IdempotencyRequest | None,
    ) -> Outcome:
        async def work(uow: UnitOfWork) -> AssetView:
            repo = AssetRepository(uow.session)
            asset = await self._locked(repo, asset_id, expected_version)
            from_state = asset.state
            check_transition(from_state, to_state)
            now = self._clock()
            if from_state is AssetState.ASSIGNED:  # only send_to_repair gets here
                await repo.close_open_assignment(asset_id, now)
            updated = await repo.set_state(
                asset_id,
                to_state,
                disposed_at=now if to_state is AssetState.DISPOSED else None,
            )
            await self._log(
                uow,
                tenant_id=tenant_id,
                actor_id=actor_id,
                asset_id=asset_id,
                from_state=from_state,
                to_state=to_state,
                reason=reason,
            )
            return to_view(updated, None)

        return await self._run(tenant_id, actor_id, idem, 200, work)

    async def assign(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        asset_id: UUID,
        *,
        user_id: UUID,
        reason: str | None,
        expected_version: int,
        idem: IdempotencyRequest | None,
    ) -> Outcome:
        async def work(uow: UnitOfWork) -> AssetView:
            repo = AssetRepository(uow.session)
            asset = await self._locked(repo, asset_id, expected_version)
            if asset.type not in ASSIGNABLE_TYPES:
                raise AssetNotAssignableError
            if asset.state is not AssetState.IN_STOCK:
                raise IllegalTransitionError(asset.state, AssetState.ASSIGNED)
            if not await self._assignee_ok(tenant_id, user_id):
                raise InvalidAssigneeError
            await repo.add_assignment(
                tenant_id=tenant_id,
                asset_id=asset_id,
                user_id=user_id,
                assigned_by=actor_id,
                now=self._clock(),
            )
            updated = await repo.set_state(asset_id, AssetState.ASSIGNED, disposed_at=None)
            await self._log(
                uow,
                tenant_id=tenant_id,
                actor_id=actor_id,
                asset_id=asset_id,
                from_state=AssetState.IN_STOCK,
                to_state=AssetState.ASSIGNED,
                reason=reason,
                extra={"user_id": str(user_id)},
            )
            return to_view(updated, user_id)

        return await self._run(tenant_id, actor_id, idem, 201, work)

    async def return_asset(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        asset_id: UUID,
        *,
        reason: str | None,
        expected_version: int,
        idem: IdempotencyRequest | None,
    ) -> Outcome:
        async def work(uow: UnitOfWork) -> AssetView:
            repo = AssetRepository(uow.session)
            asset = await self._locked(repo, asset_id, expected_version)
            if asset.state is not AssetState.ASSIGNED:
                raise IllegalTransitionError(asset.state, AssetState.IN_STOCK)
            holder = await repo.holder_of(asset_id)
            await repo.close_open_assignment(asset_id, self._clock())
            updated = await repo.set_state(asset_id, AssetState.IN_STOCK, disposed_at=None)
            await self._log(
                uow,
                tenant_id=tenant_id,
                actor_id=actor_id,
                asset_id=asset_id,
                from_state=AssetState.ASSIGNED,
                to_state=AssetState.IN_STOCK,
                reason=reason,
                extra={"user_id": str(holder)},
            )
            return to_view(updated, None)

        return await self._run(tenant_id, actor_id, idem, 200, work)

    async def history(
        self, tenant_id: UUID, asset_id: UUID, *, cursor: str | None, limit: int
    ) -> tuple[list[HistoryView], str | None]:
        query = fingerprint(resource="asset-history", asset=str(asset_id))
        after = _decode_after(self._cursors, cursor, query)
        async with self._uow(tenant_id) as uow:
            repo = AssetRepository(uow.session)
            if await repo.get(asset_id) is None:
                raise NotFoundError
            rows = await repo.list_history(asset_id, after=after, limit=limit + 1)
        page, extra = rows[:limit], rows[limit:]
        views = [_history_view(r) for r in page]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].occurred_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return views, next_cursor

    async def assignments(
        self, tenant_id: UUID, asset_id: UUID, *, cursor: str | None, limit: int
    ) -> tuple[list[AssignmentView], str | None]:
        query = fingerprint(resource="asset-assignments", asset=str(asset_id))
        after = _decode_after(self._cursors, cursor, query)
        async with self._uow(tenant_id) as uow:
            repo = AssetRepository(uow.session)
            if await repo.get(asset_id) is None:
                raise NotFoundError
            rows = await repo.list_assignments(asset_id, after=after, limit=limit + 1)
        page, extra = rows[:limit], rows[limit:]
        views = [_assignment_view(r) for r in page]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].assigned_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return views, next_cursor

    @staticmethod
    async def _locked(repo: AssetRepository, asset_id: UUID, expected_version: int) -> Asset:
        asset = await repo.get_for_update(asset_id)
        if asset is None:
            raise NotFoundError
        if asset.version != expected_version:
            raise StaleVersionError
        return asset

    @staticmethod
    async def _log(
        uow: UnitOfWork,
        *,
        tenant_id: UUID,
        actor_id: UUID,
        asset_id: UUID,
        from_state: AssetState,
        to_state: AssetState,
        reason: str | None,
        extra: dict[str, str] | None = None,
    ) -> None:
        await AssetRepository(uow.session).add_history(
            tenant_id=tenant_id,
            asset_id=asset_id,
            from_state=from_state,
            to_state=to_state,
            actor_id=actor_id,
            reason=reason,
        )
        await audit(
            uow.session,
            tenant_id=tenant_id,
            actor_id=actor_id,
            action="asset.transitioned",
            resource_type="asset",
            resource_id=asset_id,
            details={
                "from": from_state.value,
                "to": to_state.value,
                "reason": reason,
                **(extra or {}),
            },
        )


def _history_view(row: AssetStateHistory) -> HistoryView:
    return HistoryView(
        id=row.id,
        from_state=row.from_state,
        to_state=row.to_state,
        actor_id=row.actor_id,
        reason=row.reason,
        occurred_at=row.occurred_at,
    )


def _assignment_view(row: Assignment) -> AssignmentView:
    return AssignmentView(
        id=row.id,
        asset_id=row.asset_id,
        user_id=row.user_id,
        assigned_by=row.assigned_by,
        assigned_at=row.assigned_at,
        returned_at=row.returned_at,
    )
