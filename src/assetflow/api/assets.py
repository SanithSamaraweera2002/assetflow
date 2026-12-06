"""Asset endpoints: CRUD, state transitions, assignments, history (commands as sub-resources)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from assetflow.api.deps import (
    current_principal,
    expected_version,
    get_container,
    idempotency_request,
    secured,
    set_etag,
)
from assetflow.api.schemas import (
    AssetCreate,
    AssetOut,
    AssetsQuery,
    AssetUpdate,
    AssignmentOut,
    AssignRequest,
    HistoryOut,
    PageQuery,
    ReturnRequest,
    TransitionRequest,
)
from assetflow.modules.assets.api import NewAsset, Outcome
from assetflow.platform.pagination import Page
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal, Role

router = APIRouter(prefix="/api/v1", tags=["assets"])


def _reply(response: Response, outcome: Outcome, *, location: bool = False) -> AssetOut:
    response.status_code = outcome.status_code
    set_etag(response, outcome.view.version)
    if outcome.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    if location:
        response.headers["Location"] = f"/api/v1/assets/{outcome.view.id}"
    return AssetOut.from_view(outcome.view)


@router.get(
    "/assets",
    response_model=Page[AssetOut],
    operation_id="assets_list",
    **secured(Action.ASSET_LIST),
)
async def list_assets(
    request: Request,
    query: Annotated[AssetsQuery, Query()],
    principal: Annotated[Principal, Depends(current_principal)],
) -> Page[AssetOut]:
    views, next_cursor = await get_container(request).assets.list_assets(
        principal.tenant_id,
        descending=query.sort.startswith("-"),
        cursor=query.cursor,
        limit=query.limit,
        state=query.state,
        type_=query.type,
    )
    return Page[AssetOut](items=[AssetOut.from_view(v) for v in views], next_cursor=next_cursor)


@router.post(
    "/assets",
    response_model=AssetOut,
    status_code=201,
    operation_id="assets_create",
    **secured(Action.ASSET_CREATE),
)
async def create_asset(
    body: AssetCreate,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> AssetOut:
    idem = idempotency_request(request, body.model_dump(mode="json"))
    outcome = await get_container(request).assets.create(
        principal.tenant_id,
        principal.user_id,
        NewAsset(**body.model_dump()),
        idem,
    )
    return _reply(response, outcome, location=True)


@router.get(
    "/me/assets",
    response_model=list[AssetOut],
    operation_id="me_assets",
    **secured(Action.ME_ASSETS),
)
async def my_assets(
    request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> list[AssetOut]:
    views = await get_container(request).assets.list_held_by(principal.tenant_id, principal.user_id)
    return [AssetOut.from_view(v) for v in views]


@router.get(
    "/assets/{asset_id}",
    response_model=AssetOut,
    operation_id="assets_get",
    **secured(Action.ASSET_READ),
)
async def get_asset(
    asset_id: UUID,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> AssetOut:
    only_if_held_by = principal.user_id if principal.role is Role.REQUESTER else None
    view = await get_container(request).assets.get(
        principal.tenant_id, asset_id, only_if_held_by=only_if_held_by
    )
    set_etag(response, view.version)
    return AssetOut.from_view(view)


@router.patch(
    "/assets/{asset_id}",
    response_model=AssetOut,
    operation_id="assets_update",
    **secured(Action.ASSET_UPDATE),
)
async def update_asset(
    asset_id: UUID,
    body: AssetUpdate,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> AssetOut:
    version = expected_version(request)
    view = await get_container(request).assets.update(
        principal.tenant_id,
        principal.user_id,
        asset_id,
        expected_version=version,
        changes=body.model_dump(exclude_unset=True),
    )
    set_etag(response, view.version)
    return AssetOut.from_view(view)


@router.post(
    "/assets/{asset_id}/transitions",
    response_model=AssetOut,
    operation_id="assets_transition",
    **secured(Action.ASSET_TRANSITION),
)
async def transition_asset(
    asset_id: UUID,
    body: TransitionRequest,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> AssetOut:
    version = expected_version(request)
    outcome = await get_container(request).assets.transition(
        principal.tenant_id,
        principal.user_id,
        asset_id,
        to_state=body.to_state,
        reason=body.reason,
        expected_version=version,
        idem=idempotency_request(request, body.model_dump(mode="json")),
    )
    return _reply(response, outcome)


@router.get(
    "/assets/{asset_id}/history",
    response_model=Page[HistoryOut],
    operation_id="assets_history",
    **secured(Action.ASSET_HISTORY),
)
async def asset_history(
    asset_id: UUID,
    request: Request,
    query: Annotated[PageQuery, Query()],
    principal: Annotated[Principal, Depends(current_principal)],
) -> Page[HistoryOut]:
    views, next_cursor = await get_container(request).assets.history(
        principal.tenant_id, asset_id, cursor=query.cursor, limit=query.limit
    )
    return Page[HistoryOut](
        items=[HistoryOut.model_validate(v, from_attributes=True) for v in views],
        next_cursor=next_cursor,
    )


@router.post(
    "/assets/{asset_id}/assignments",
    response_model=AssetOut,
    status_code=201,
    operation_id="assets_assign",
    **secured(Action.ASSET_ASSIGN),
)
async def assign_asset(
    asset_id: UUID,
    body: AssignRequest,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> AssetOut:
    version = expected_version(request)
    outcome = await get_container(request).assets.assign(
        principal.tenant_id,
        principal.user_id,
        asset_id,
        user_id=body.user_id,
        reason=body.reason,
        expected_version=version,
        idem=idempotency_request(request, body.model_dump(mode="json")),
    )
    return _reply(response, outcome)


@router.post(
    "/assets/{asset_id}/assignments/current/return",
    response_model=AssetOut,
    operation_id="assets_return",
    **secured(Action.ASSET_RETURN),
)
async def return_asset(
    asset_id: UUID,
    body: ReturnRequest,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> AssetOut:
    version = expected_version(request)
    outcome = await get_container(request).assets.return_asset(
        principal.tenant_id,
        principal.user_id,
        asset_id,
        reason=body.reason,
        expected_version=version,
        idem=idempotency_request(request, body.model_dump(mode="json")),
    )
    return _reply(response, outcome)


@router.get(
    "/assets/{asset_id}/assignments",
    response_model=Page[AssignmentOut],
    operation_id="assets_assignments",
    **secured(Action.ASSIGNMENT_LIST),
)
async def list_assignments(
    asset_id: UUID,
    request: Request,
    query: Annotated[PageQuery, Query()],
    principal: Annotated[Principal, Depends(current_principal)],
) -> Page[AssignmentOut]:
    views, next_cursor = await get_container(request).assets.assignments(
        principal.tenant_id, asset_id, cursor=query.cursor, limit=query.limit
    )
    return Page[AssignmentOut](
        items=[AssignmentOut.model_validate(v, from_attributes=True) for v in views],
        next_cursor=next_cursor,
    )
