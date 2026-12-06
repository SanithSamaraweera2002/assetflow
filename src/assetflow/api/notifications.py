"""In-app notifications for the signed-in user."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from assetflow.api.deps import current_principal, get_container, secured
from assetflow.api.schemas import NotificationOut, NotificationsQuery
from assetflow.platform.errors import ProblemError
from assetflow.platform.pagination import Page
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/me/notifications", tags=["notifications"])
Caller = Annotated[Principal, Depends(current_principal)]


@router.get(
    "",
    response_model=Page[NotificationOut],
    operation_id="notifications_list",
    **secured(Action.NOTIFICATION_LIST),
)
async def list_notifications(
    request: Request, query: Annotated[NotificationsQuery, Query()], principal: Caller
) -> Page[NotificationOut]:
    views, next_cursor = await get_container(request).notifications.list(
        principal.tenant_id,
        principal.user_id,
        unread_only=query.unread_only,
        cursor=query.cursor,
        limit=query.limit,
    )
    return Page[NotificationOut](
        items=[NotificationOut.model_validate(v, from_attributes=True) for v in views],
        next_cursor=next_cursor,
    )


@router.post(
    "/{notification_id}/read",
    status_code=204,
    operation_id="notifications_read",
    **secured(Action.NOTIFICATION_READ),
)
async def mark_read(notification_id: UUID, request: Request, principal: Caller) -> Response:
    found = await get_container(request).notifications.mark_read(
        principal.tenant_id, principal.user_id, notification_id
    )
    if not found:
        raise ProblemError(404, "resource.not_found", "Resource not found")
    return Response(status_code=204)
