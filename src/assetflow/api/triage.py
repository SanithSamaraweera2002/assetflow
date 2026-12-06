"""Triage suggestions: read the proposal for a ticket, accept it (applies it) or reject it."""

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
from assetflow.api.schemas import SuggestionOut, TicketOut
from assetflow.modules.triage.api import AlreadyDecidedError
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/tickets/{ticket_id}/triage", tags=["triage"])
Caller = Annotated[Principal, Depends(current_principal)]


@router.get(
    "", response_model=SuggestionOut, operation_id="triage_get", **secured(Action.TRIAGE_READ)
)
async def get_suggestion(ticket_id: UUID, request: Request, principal: Caller) -> SuggestionOut:
    view = await get_container(request).triage.get(principal.tenant_id, ticket_id)
    return SuggestionOut.model_validate(view, from_attributes=True)


@router.post(
    "/accept",
    response_model=TicketOut,
    operation_id="triage_accept",
    **secured(Action.TRIAGE_DECIDE),
)
async def accept_suggestion(
    ticket_id: UUID, request: Request, response: Response, principal: Caller
) -> TicketOut:
    """Apply the suggested category, priority and assignee through the normal ticket update."""
    version = expected_version(request)
    container = get_container(request)
    suggestion = await container.triage.get(principal.tenant_id, ticket_id)
    if suggestion.status != "pending":
        raise AlreadyDecidedError
    changes: dict[str, object] = {
        "category": suggestion.category.value,
        "priority": suggestion.priority.value,
    }
    if suggestion.assignee_id is not None:
        changes["assignee_id"] = suggestion.assignee_id
    ticket = await container.tickets.update(
        principal, ticket_id, expected_version=version, changes=changes
    )
    await container.triage.decide(principal.tenant_id, principal.user_id, ticket_id, accepted=True)
    set_etag(response, ticket.version)
    return TicketOut.from_view(ticket)


@router.post(
    "/reject",
    response_model=SuggestionOut,
    operation_id="triage_reject",
    **secured(Action.TRIAGE_DECIDE),
)
async def reject_suggestion(ticket_id: UUID, request: Request, principal: Caller) -> SuggestionOut:
    view = await get_container(request).triage.decide(
        principal.tenant_id, principal.user_id, ticket_id, accepted=False
    )
    return SuggestionOut.model_validate(view, from_attributes=True)
