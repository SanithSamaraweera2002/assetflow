"""User management endpoints (admin), with keyset pagination and optimistic concurrency."""

import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from assetflow.api.deps import current_principal, get_container, secured
from assetflow.api.schemas import UserCreate, UserOut, UsersQuery, UserUpdate
from assetflow.modules.identity.api import UserView
from assetflow.platform.errors import ProblemError
from assetflow.platform.pagination import Page
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/users", tags=["users"])
_IF_MATCH = re.compile(r'"v(\d{1,9})"')


def _etag(response: Response, view: UserView) -> None:
    response.headers["ETag"] = f'"v{view.version}"'


def _expected_version(request: Request) -> int:
    raw = request.headers.get("if-match")
    if raw is None:
        raise ProblemError(
            428,
            "request.precondition_required",
            "Precondition required",
            "Send the current ETag in the If-Match header.",
        )
    match = _IF_MATCH.fullmatch(raw.strip())
    if match is None:
        raise ProblemError(400, "request.invalid_if_match", "Invalid If-Match header")
    return int(match[1])


@router.get(
    "", response_model=Page[UserOut], operation_id="users_list", **secured(Action.USER_LIST)
)
async def list_users(
    request: Request,
    query: Annotated[UsersQuery, Query()],
    principal: Annotated[Principal, Depends(current_principal)],
) -> Page[UserOut]:
    views, next_cursor = await get_container(request).users.list(
        principal.tenant_id,
        descending=query.sort.startswith("-"),
        cursor=query.cursor,
        limit=query.limit,
        role=query.role,
        is_active=query.is_active,
    )
    return Page[UserOut](items=[UserOut.from_view(v) for v in views], next_cursor=next_cursor)


@router.post(
    "",
    response_model=UserOut,
    status_code=201,
    operation_id="users_create",
    **secured(Action.USER_CREATE),
)
async def create_user(
    body: UserCreate,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> UserOut:
    view = await get_container(request).users.create(
        principal.tenant_id,
        email=body.email,
        password=body.password,
        display_name=body.display_name,
        role=body.role,
    )
    response.headers["Location"] = f"/api/v1/users/{view.id}"
    _etag(response, view)
    return UserOut.from_view(view)


@router.get(
    "/{user_id}", response_model=UserOut, operation_id="users_get", **secured(Action.USER_READ)
)
async def get_user(
    user_id: UUID,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> UserOut:
    view = await get_container(request).users.get(principal.tenant_id, user_id)
    _etag(response, view)
    return UserOut.from_view(view)


@router.patch(
    "/{user_id}",
    response_model=UserOut,
    operation_id="users_update",
    **secured(Action.USER_UPDATE),
)
async def update_user(
    user_id: UUID,
    body: UserUpdate,
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> UserOut:
    expected = _expected_version(request)
    changes = body.model_dump(exclude_unset=True)
    view = await get_container(request).users.update(
        principal.tenant_id, user_id, expected_version=expected, changes=changes
    )
    _etag(response, view)
    return UserOut.from_view(view)
