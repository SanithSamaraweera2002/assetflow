"""Maintenance records and licence seats, as sub-resources of an asset."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from assetflow.api.deps import current_principal, get_container, secured
from assetflow.api.schemas import (
    MaintenanceCloseIn,
    MaintenanceOpen,
    MaintenanceOut,
    SeatAssign,
    SeatsOut,
)
from assetflow.modules.assets.api import MaintenanceClose
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/assets/{asset_id}", tags=["maintenance"])
Caller = Annotated[Principal, Depends(current_principal)]


@router.get(
    "/maintenance",
    response_model=list[MaintenanceOut],
    operation_id="maintenance_list",
    **secured(Action.MAINTENANCE_LIST),
)
async def list_maintenance(
    asset_id: UUID, request: Request, principal: Caller
) -> list[MaintenanceOut]:
    views = await get_container(request).maintenance.list(principal.tenant_id, asset_id)
    return [MaintenanceOut.model_validate(v, from_attributes=True) for v in views]


@router.post(
    "/maintenance",
    response_model=MaintenanceOut,
    status_code=201,
    operation_id="maintenance_open",
    **secured(Action.MAINTENANCE_WRITE),
)
async def open_maintenance(
    asset_id: UUID, body: MaintenanceOpen, request: Request, principal: Caller
) -> MaintenanceOut:
    view = await get_container(request).maintenance.open(
        principal.tenant_id,
        principal.user_id,
        asset_id,
        kind=body.kind,
        description=body.description,
    )
    return MaintenanceOut.model_validate(view, from_attributes=True)


@router.post(
    "/maintenance/{record_id}/close",
    response_model=MaintenanceOut,
    operation_id="maintenance_close",
    **secured(Action.MAINTENANCE_WRITE),
)
async def close_maintenance(
    asset_id: UUID, record_id: UUID, body: MaintenanceCloseIn, request: Request, principal: Caller
) -> MaintenanceOut:
    view = await get_container(request).maintenance.close(
        principal.tenant_id,
        principal.user_id,
        asset_id,
        record_id,
        MaintenanceClose(outcome=body.outcome, notes=body.notes, cost=body.cost),
    )
    return MaintenanceOut.model_validate(view, from_attributes=True)


@router.get(
    "/seats", response_model=SeatsOut, operation_id="seats_get", **secured(Action.SEAT_LIST)
)
async def get_seats(asset_id: UUID, request: Request, principal: Caller) -> SeatsOut:
    view = await get_container(request).seats.get(principal.tenant_id, asset_id)
    return SeatsOut.model_validate(view, from_attributes=True)


@router.post(
    "/seats",
    response_model=SeatsOut,
    status_code=201,
    operation_id="seats_assign",
    **secured(Action.SEAT_WRITE),
)
async def assign_seat(
    asset_id: UUID, body: SeatAssign, request: Request, principal: Caller
) -> SeatsOut:
    view = await get_container(request).seats.assign(
        principal.tenant_id, principal.user_id, asset_id, body.user_id
    )
    return SeatsOut.model_validate(view, from_attributes=True)


@router.delete(
    "/seats/{user_id}",
    response_model=SeatsOut,
    operation_id="seats_release",
    **secured(Action.SEAT_WRITE),
)
async def release_seat(
    asset_id: UUID, user_id: UUID, request: Request, principal: Caller
) -> SeatsOut:
    view = await get_container(request).seats.release(
        principal.tenant_id, principal.user_id, asset_id, user_id
    )
    return SeatsOut.model_validate(view, from_attributes=True)
