"""Ticket endpoints: create/read/update, state commands, comments, attachment metadata."""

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
    AttachmentCreate,
    AttachmentOut,
    CommentCreate,
    CommentOut,
    PageQuery,
    TicketCreate,
    TicketEventOut,
    TicketOut,
    TicketsQuery,
    TicketTransitionRequest,
    TicketUpdate,
)
from assetflow.modules.tickets.api import NewAttachment, NewTicket, Outcome
from assetflow.platform.pagination import Page
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"])
Caller = Annotated[Principal, Depends(current_principal)]


def _reply(response: Response, outcome: Outcome, *, location: bool = False) -> TicketOut:
    response.status_code = outcome.status_code
    set_etag(response, outcome.view.version)
    if outcome.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    if location:
        response.headers["Location"] = f"/api/v1/tickets/{outcome.view.id}"
    return TicketOut.from_view(outcome.view)


@router.get(
    "", response_model=Page[TicketOut], operation_id="tickets_list", **secured(Action.TICKET_LIST)
)
async def list_tickets(
    request: Request, query: Annotated[TicketsQuery, Query()], principal: Caller
) -> Page[TicketOut]:
    views, next_cursor = await get_container(request).tickets.list_tickets(
        principal,
        descending=query.sort.startswith("-"),
        cursor=query.cursor,
        limit=query.limit,
        assignee_id=query.assignee_id,
        state=query.state,
        priority=query.priority,
        category=query.category,
    )
    return Page[TicketOut](items=[TicketOut.from_view(v) for v in views], next_cursor=next_cursor)


@router.post(
    "",
    response_model=TicketOut,
    status_code=201,
    operation_id="tickets_create",
    **secured(Action.TICKET_CREATE),
)
async def create_ticket(
    body: TicketCreate, request: Request, response: Response, principal: Caller
) -> TicketOut:
    outcome = await get_container(request).tickets.create(
        principal,
        NewTicket(
            title=body.title,
            description=body.description,
            category=body.category,
            priority=body.priority,
            asset_id=body.asset_id,
            team_id=body.team_id,
            requester_id=body.requester_id,
        ),
        idempotency_request(request, body.model_dump(mode="json")),
    )
    return _reply(response, outcome, location=True)


@router.get(
    "/{ticket_id}",
    response_model=TicketOut,
    operation_id="tickets_get",
    **secured(Action.TICKET_READ),
)
async def get_ticket(
    ticket_id: UUID, request: Request, response: Response, principal: Caller
) -> TicketOut:
    view = await get_container(request).tickets.get(principal, ticket_id)
    set_etag(response, view.version)
    return TicketOut.from_view(view)


@router.patch(
    "/{ticket_id}",
    response_model=TicketOut,
    operation_id="tickets_update",
    **secured(Action.TICKET_UPDATE),
)
async def update_ticket(
    ticket_id: UUID, body: TicketUpdate, request: Request, response: Response, principal: Caller
) -> TicketOut:
    version = expected_version(request)
    view = await get_container(request).tickets.update(
        principal,
        ticket_id,
        expected_version=version,
        changes=body.model_dump(exclude_unset=True),
    )
    set_etag(response, view.version)
    return TicketOut.from_view(view)


@router.post(
    "/{ticket_id}/transitions",
    response_model=TicketOut,
    operation_id="tickets_transition",
    **secured(Action.TICKET_TRANSITION),
)
async def transition_ticket(
    ticket_id: UUID,
    body: TicketTransitionRequest,
    request: Request,
    response: Response,
    principal: Caller,
) -> TicketOut:
    version = expected_version(request)
    outcome = await get_container(request).tickets.transition(
        principal,
        ticket_id,
        to_state=body.to_state,
        reason=body.reason,
        expected_version=version,
        idem=idempotency_request(request, body.model_dump(mode="json")),
    )
    return _reply(response, outcome)


@router.get(
    "/{ticket_id}/events",
    response_model=Page[TicketEventOut],
    operation_id="tickets_events",
    **secured(Action.TICKET_EVENTS),
)
async def ticket_events(
    ticket_id: UUID, request: Request, query: Annotated[PageQuery, Query()], principal: Caller
) -> Page[TicketEventOut]:
    views, next_cursor = await get_container(request).tickets.events(
        principal, ticket_id, cursor=query.cursor, limit=query.limit
    )
    return Page[TicketEventOut](
        items=[TicketEventOut.model_validate(v, from_attributes=True) for v in views],
        next_cursor=next_cursor,
    )


@router.get(
    "/{ticket_id}/comments",
    response_model=Page[CommentOut],
    operation_id="comments_list",
    **secured(Action.COMMENT_LIST),
)
async def list_comments(
    ticket_id: UUID, request: Request, query: Annotated[PageQuery, Query()], principal: Caller
) -> Page[CommentOut]:
    views, next_cursor = await get_container(request).tickets.comments(
        principal, ticket_id, cursor=query.cursor, limit=query.limit
    )
    return Page[CommentOut](
        items=[CommentOut.model_validate(v, from_attributes=True) for v in views],
        next_cursor=next_cursor,
    )


@router.post(
    "/{ticket_id}/comments",
    response_model=CommentOut,
    status_code=201,
    operation_id="comments_create",
    **secured(Action.COMMENT_CREATE),
)
async def create_comment(
    ticket_id: UUID, body: CommentCreate, request: Request, principal: Caller
) -> CommentOut:
    view = await get_container(request).tickets.add_comment(
        principal, ticket_id, body=body.body, visibility=body.visibility
    )
    return CommentOut.model_validate(view, from_attributes=True)


@router.get(
    "/{ticket_id}/attachments",
    response_model=Page[AttachmentOut],
    operation_id="attachments_list",
    **secured(Action.ATTACHMENT_LIST),
)
async def list_attachments(
    ticket_id: UUID, request: Request, query: Annotated[PageQuery, Query()], principal: Caller
) -> Page[AttachmentOut]:
    views, next_cursor = await get_container(request).tickets.attachments(
        principal, ticket_id, cursor=query.cursor, limit=query.limit
    )
    return Page[AttachmentOut](
        items=[AttachmentOut.model_validate(v, from_attributes=True) for v in views],
        next_cursor=next_cursor,
    )


@router.post(
    "/{ticket_id}/attachments",
    response_model=AttachmentOut,
    status_code=201,
    operation_id="attachments_create",
    **secured(Action.ATTACHMENT_CREATE),
)
async def create_attachment(
    ticket_id: UUID, body: AttachmentCreate, request: Request, principal: Caller
) -> AttachmentOut:
    view = await get_container(request).tickets.add_attachment(
        principal,
        ticket_id,
        NewAttachment(
            filename=body.filename,
            content_type=body.content_type,
            size_bytes=body.size_bytes,
            sha256=body.sha256,
        ),
    )
    return AttachmentOut.model_validate(view, from_attributes=True)
