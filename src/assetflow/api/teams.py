"""Teams: staff groups that can own tickets and hear about them."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from assetflow.api.deps import (
    current_principal,
    expected_version,
    get_container,
    secured,
    set_etag,
)
from assetflow.api.schemas import TeamCreate, TeamOut, TeamUpdate
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/teams", tags=["teams"])
Caller = Annotated[Principal, Depends(current_principal)]


def _out(response: Response, view: object) -> TeamOut:
    out = TeamOut.model_validate(view, from_attributes=True)
    set_etag(response, out.version)
    return out


@router.get(
    "", response_model=list[TeamOut], operation_id="teams_list", **secured(Action.TEAM_LIST)
)
async def list_teams(request: Request, principal: Caller) -> list[TeamOut]:
    views = await get_container(request).teams.list(principal.tenant_id)
    return [TeamOut.model_validate(v, from_attributes=True) for v in views]


@router.get(
    "/{team_id}", response_model=TeamOut, operation_id="teams_get", **secured(Action.TEAM_LIST)
)
async def get_team(
    team_id: UUID, request: Request, response: Response, principal: Caller
) -> TeamOut:
    return _out(response, await get_container(request).teams.get(principal.tenant_id, team_id))


@router.post(
    "",
    response_model=TeamOut,
    status_code=201,
    operation_id="teams_create",
    **secured(Action.TEAM_WRITE),
)
async def create_team(
    body: TeamCreate, request: Request, response: Response, principal: Caller
) -> TeamOut:
    view = await get_container(request).teams.create(
        principal.tenant_id, principal.user_id, name=body.name, description=body.description
    )
    response.headers["Location"] = f"/api/v1/teams/{view.id}"
    return _out(response, view)


@router.patch(
    "/{team_id}", response_model=TeamOut, operation_id="teams_update", **secured(Action.TEAM_WRITE)
)
async def update_team(
    team_id: UUID, body: TeamUpdate, request: Request, response: Response, principal: Caller
) -> TeamOut:
    view = await get_container(request).teams.update(
        principal.tenant_id,
        principal.user_id,
        team_id,
        expected_version=expected_version(request),
        name=body.name,
        description=body.description,
    )
    return _out(response, view)


@router.delete(
    "/{team_id}", status_code=204, operation_id="teams_delete", **secured(Action.TEAM_WRITE)
)
async def delete_team(team_id: UUID, request: Request, principal: Caller) -> Response:
    await get_container(request).teams.delete(principal.tenant_id, principal.user_id, team_id)
    return Response(status_code=204)


@router.put(
    "/{team_id}/members/{user_id}",
    response_model=TeamOut,
    operation_id="teams_member_add",
    **secured(Action.TEAM_WRITE),
)
async def add_member(
    team_id: UUID, user_id: UUID, request: Request, response: Response, principal: Caller
) -> TeamOut:
    view = await get_container(request).teams.add_member(
        principal.tenant_id, principal.user_id, team_id, user_id
    )
    return _out(response, view)


@router.delete(
    "/{team_id}/members/{user_id}",
    response_model=TeamOut,
    operation_id="teams_member_remove",
    **secured(Action.TEAM_WRITE),
)
async def remove_member(
    team_id: UUID, user_id: UUID, request: Request, response: Response, principal: Caller
) -> TeamOut:
    view = await get_container(request).teams.remove_member(
        principal.tenant_id, principal.user_id, team_id, user_id
    )
    return _out(response, view)
