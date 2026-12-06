"""Ticket use cases. Each command is one transaction: state, history, SLA clocks, audit, outbox."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, TypeAdapter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.modules.audit.api import record as audit
from assetflow.modules.identity.api import NotFoundError, StaleVersionError
from assetflow.modules.sla.api import Breach, ClockView, SlaService
from assetflow.modules.tickets.domain import (
    STAFF_ROLES,
    AssigneeRequiredError,
    CommentVisibility,
    FieldForbiddenError,
    InvalidReferenceError,
    TicketCategory,
    TicketClosedError,
    TicketPriority,
    TicketState,
    check_transition,
    label,
)
from assetflow.modules.tickets.persistence import AttachmentMeta, Comment, Ticket, TicketEvent
from assetflow.modules.tickets.repository import TicketRepository
from assetflow.platform import outbox
from assetflow.platform.db.uow import UnitOfWork, UowFactory
from assetflow.platform.idempotency import IdempotencyRequest, run_idempotent
from assetflow.platform.pagination import CursorCodec, decode_time_id, fingerprint
from assetflow.platform.principal import Principal, Role

type Clock = Callable[[], datetime]
type UserCheck = Callable[[UUID, UUID], Awaitable[bool]]


class TicketView(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    number: int
    number_label: str
    requester_id: UUID
    assignee_id: UUID | None
    asset_id: UUID | None
    team_id: UUID | None
    title: str
    description: str
    category: TicketCategory
    priority: TicketPriority
    state: TicketState
    resolved_at: datetime | None
    closed_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    sla: list[ClockView]


class TicketEventView(BaseModel):
    id: UUID
    from_state: TicketState | None
    to_state: TicketState
    actor_id: UUID
    reason: str | None
    occurred_at: datetime


class CommentView(BaseModel):
    id: UUID
    ticket_id: UUID
    author_id: UUID
    body: str
    visibility: CommentVisibility
    created_at: datetime


class AttachmentView(BaseModel):
    id: UUID
    ticket_id: UUID
    uploaded_by: UUID
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    storage_key: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Outcome:
    view: TicketView
    status_code: int
    replayed: bool


@dataclass(frozen=True, slots=True)
class NewTicket:
    title: str
    description: str
    category: TicketCategory
    priority: TicketPriority | None
    asset_id: UUID | None
    requester_id: UUID | None
    team_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class NewAttachment:
    filename: str
    content_type: str
    size_bytes: int
    sha256: str


_VIEW = TypeAdapter(TicketView)
_DEFAULT_PRIORITY = TicketPriority.MEDIUM


def _to_view(ticket: Ticket, clocks: list[ClockView]) -> TicketView:
    return TicketView(
        id=ticket.id,
        number=ticket.number,
        number_label=label(ticket.number),
        requester_id=ticket.requester_id,
        assignee_id=ticket.assignee_id,
        asset_id=ticket.asset_id,
        team_id=ticket.team_id,
        title=ticket.title,
        description=ticket.description,
        category=ticket.category,
        priority=ticket.priority,
        state=ticket.state,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        version=ticket.version,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        sla=clocks,
    )


def _payload(ticket: Ticket, **extra: Any) -> dict[str, Any]:
    return {
        "ticket_id": str(ticket.id),
        "number": label(ticket.number),
        "title": ticket.title,
        "requester_id": str(ticket.requester_id),
        "assignee_id": str(ticket.assignee_id) if ticket.assignee_id else None,
        "team_id": str(ticket.team_id) if ticket.team_id else None,
        "state": ticket.state.value,
        **extra,
    }


async def ticket_brief(session: AsyncSession, ticket_id: UUID) -> dict[str, Any]:
    """The facts an event consumer needs about a ticket, for events raised by other modules."""
    row = (
        await session.execute(
            text(
                "SELECT id, number, title, requester_id, assignee_id, team_id, "
                "state::text AS state FROM tickets WHERE id = :id"
            ),
            {"id": ticket_id},
        )
    ).one()
    return {
        "ticket_id": str(row.id),
        "number": label(row.number),
        "title": row.title,
        "requester_id": str(row.requester_id),
        "assignee_id": str(row.assignee_id) if row.assignee_id else None,
        "team_id": str(row.team_id) if row.team_id else None,
        "state": row.state,
    }


class TicketService:
    def __init__(
        self,
        *,
        uow_factory: UowFactory,
        cursors: CursorCodec,
        sla: SlaService,
        staff_check: UserCheck,
        user_check: UserCheck,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self._uow = uow_factory
        self._cursors = cursors
        self._sla = sla
        self._is_staff = staff_check
        self._is_active = user_check
        self._clock = clock

    # ---- helpers --------------------------------------------------------------------------

    async def _run(
        self,
        tenant_id: UUID,
        actor_id: UUID,
        idem: IdempotencyRequest | None,
        status_code: int,
        work: Callable[[UnitOfWork], Awaitable[TicketView]],
    ) -> Outcome:
        async with self._uow(tenant_id) as uow:
            result = await run_idempotent(
                uow.session,
                tenant_id,
                actor_id,
                idem,
                status_code=status_code,
                adapter=_VIEW,
                work=lambda: work(uow),
            )
        return Outcome(result.value, result.status_code, result.replayed)

    async def _visible(
        self, repo: TicketRepository, principal: Principal, ticket_id: UUID, *, lock: bool = False
    ) -> Ticket:
        ticket = await (repo.get_for_update(ticket_id) if lock else repo.get(ticket_id))
        if ticket is None:
            raise NotFoundError
        if principal.role is Role.REQUESTER and ticket.requester_id != principal.user_id:
            raise NotFoundError  # do not reveal that someone else's ticket exists
        return ticket

    async def _announce_breaches(
        self, session: AsyncSession, principal: Principal, ticket: Ticket, breaches: list[Breach]
    ) -> None:
        await self._sla.announce_breaches(
            session, principal.tenant_id, ticket.id, breaches, ticket_brief
        )

    async def _with_clocks(self, session: AsyncSession, ticket: Ticket) -> TicketView:
        clocks = await self._sla.clocks_for(session, [ticket.id])
        return _to_view(ticket, clocks.get(ticket.id, []))

    async def _publish(
        self,
        session: AsyncSession,
        ticket: Ticket,
        type_: str,
        actor_id: UUID,
        **extra: Any,
    ) -> None:
        await outbox.enqueue(
            session,
            tenant_id=ticket.tenant_id,
            aggregate_type="ticket",
            aggregate_id=ticket.id,
            type_=type_,
            payload=_payload(ticket, actor_id=str(actor_id), **extra),
        )

    # ---- commands --------------------------------------------------------------------------

    async def create(
        self, principal: Principal, data: NewTicket, idem: IdempotencyRequest | None
    ) -> Outcome:
        tenant_id = principal.tenant_id
        is_staff = principal.role in STAFF_ROLES

        async def work(uow: UnitOfWork) -> TicketView:
            if not is_staff and (
                data.priority is not None or data.requester_id is not None or data.team_id
            ):
                raise FieldForbiddenError(
                    "priority" if data.priority else "team_id" if data.team_id else "requester_id"
                )
            requester_id = data.requester_id or principal.user_id
            if requester_id != principal.user_id and not await self._is_active(
                tenant_id, requester_id
            ):
                raise InvalidReferenceError("requester_id")
            repo = TicketRepository(uow.session)
            ticket = await repo.add(
                tenant_id=tenant_id,
                number=await repo.next_number(tenant_id),
                requester_id=requester_id,
                asset_id=data.asset_id,
                team_id=data.team_id,
                title=data.title,
                description=data.description,
                category=data.category,
                priority=data.priority or _DEFAULT_PRIORITY,
            )
            await repo.add_event(
                tenant_id=tenant_id,
                ticket_id=ticket.id,
                from_state=None,
                to_state=TicketState.NEW,
                actor_id=principal.user_id,
                reason="created",
            )
            await self._sla.on_ticket_created(uow.session, tenant_id, ticket.id, ticket.priority)
            await self._publish(uow.session, ticket, "ticket.created", principal.user_id)
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=principal.user_id,
                action="ticket.created",
                resource_type="ticket",
                resource_id=ticket.id,
                details={"number": label(ticket.number), "priority": ticket.priority.value},
            )
            return await self._with_clocks(uow.session, ticket)

        return await self._run(tenant_id, principal.user_id, idem, 201, work)

    async def update(
        self,
        principal: Principal,
        ticket_id: UUID,
        *,
        expected_version: int,
        changes: dict[str, Any],
    ) -> TicketView:
        tenant_id = principal.tenant_id
        async with self._uow(tenant_id) as uow:
            repo = TicketRepository(uow.session)
            current = await repo.get_for_update(ticket_id)
            if current is None:
                raise NotFoundError
            if current.version != expected_version:
                raise StaleVersionError
            if current.state is TicketState.CLOSED:
                raise TicketClosedError
            new_assignee = changes.get("assignee_id")
            if new_assignee is not None and not await self._is_staff(tenant_id, new_assignee):
                raise InvalidReferenceError("assignee_id")
            was_priority, was_assignee = current.priority, current.assignee_id
            ticket = await repo.update_fields(ticket_id, expected_version, changes)
            if ticket is None:  # cannot happen under the row lock; keep the invariant explicit
                raise StaleVersionError
            if "priority" in changes and changes["priority"] != was_priority:
                await self._sla.on_priority_changed(
                    uow.session, tenant_id, ticket_id, ticket.priority.value
                )
            if "assignee_id" in changes and changes["assignee_id"] != was_assignee:
                await self._publish(
                    uow.session,
                    ticket,
                    "ticket.assigned",
                    principal.user_id,
                    previous_assignee_id=str(was_assignee) if was_assignee else None,
                )
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=principal.user_id,
                action="ticket.updated",
                resource_type="ticket",
                resource_id=ticket_id,
                details={"fields": sorted(changes)},
            )
            return await self._with_clocks(uow.session, ticket)

    async def transition(
        self,
        principal: Principal,
        ticket_id: UUID,
        *,
        to_state: TicketState,
        reason: str | None,
        expected_version: int,
        idem: IdempotencyRequest | None,
    ) -> Outcome:
        tenant_id = principal.tenant_id

        async def work(uow: UnitOfWork) -> TicketView:
            repo = TicketRepository(uow.session)
            ticket = await self._visible(repo, principal, ticket_id, lock=True)
            if ticket.version != expected_version:
                raise StaleVersionError
            from_state = ticket.state
            check_transition(from_state, to_state, principal.role)
            takes_ownership = False
            if to_state is TicketState.IN_PROGRESS and ticket.assignee_id is None:
                if principal.role not in STAFF_ROLES:
                    raise AssigneeRequiredError
                takes_ownership = True  # starting work claims an unassigned ticket
            now = self._clock()
            updated = await repo.set_state(
                ticket_id,
                to_state,
                assignee_id=principal.user_id if takes_ownership else None,
                now=now,
            )
            await repo.add_event(
                tenant_id=tenant_id,
                ticket_id=ticket_id,
                from_state=from_state,
                to_state=to_state,
                actor_id=principal.user_id,
                reason=reason,
            )
            breaches = await self._sla.on_state_change(
                uow.session, tenant_id, ticket_id, from_state.value, to_state.value
            )
            await self._announce_breaches(uow.session, principal, updated, breaches)
            await self._publish(
                uow.session,
                updated,
                "ticket.transitioned",
                principal.user_id,
                from_state=from_state.value,
                to_state=to_state.value,
                reason=reason,
            )
            if takes_ownership:
                await self._publish(uow.session, updated, "ticket.assigned", principal.user_id)
            await audit(
                uow.session,
                tenant_id=tenant_id,
                actor_id=principal.user_id,
                action="ticket.transitioned",
                resource_type="ticket",
                resource_id=ticket_id,
                details={"from": from_state.value, "to": to_state.value, "reason": reason},
            )
            return await self._with_clocks(uow.session, updated)

        return await self._run(tenant_id, principal.user_id, idem, 200, work)

    async def add_comment(
        self,
        principal: Principal,
        ticket_id: UUID,
        *,
        body: str,
        visibility: CommentVisibility,
    ) -> CommentView:
        tenant_id = principal.tenant_id
        is_staff = principal.role in STAFF_ROLES
        if not is_staff and visibility is CommentVisibility.INTERNAL:
            raise FieldForbiddenError("visibility")
        async with self._uow(tenant_id) as uow:
            repo = TicketRepository(uow.session)
            ticket = await self._visible(repo, principal, ticket_id, lock=True)
            if ticket.state is TicketState.CLOSED:
                raise TicketClosedError
            comment = await repo.add_comment(
                tenant_id=tenant_id,
                ticket_id=ticket_id,
                author_id=principal.user_id,
                body=body,
                visibility=visibility,
            )
            if is_staff and visibility is CommentVisibility.PUBLIC:
                breaches = await self._sla.on_first_response(uow.session, tenant_id, ticket_id)
                await self._announce_breaches(uow.session, principal, ticket, breaches)
            await self._publish(
                uow.session,
                ticket,
                "ticket.commented",
                principal.user_id,
                visibility=visibility.value,
                comment_id=str(comment.id),
            )
            return _comment_view(comment)

    async def add_attachment(
        self, principal: Principal, ticket_id: UUID, data: NewAttachment
    ) -> AttachmentView:
        tenant_id = principal.tenant_id
        async with self._uow(tenant_id) as uow:
            repo = TicketRepository(uow.session)
            ticket = await self._visible(repo, principal, ticket_id)
            if ticket.state is TicketState.CLOSED:
                raise TicketClosedError
            row = await repo.add_attachment(
                tenant_id=tenant_id,
                ticket_id=ticket_id,
                uploaded_by=principal.user_id,
                filename=data.filename,
                content_type=data.content_type,
                size_bytes=data.size_bytes,
                sha256=data.sha256,
                storage_key=f"{tenant_id}/{ticket_id}/{uuid.uuid4()}",
            )
            return _attachment_view(row)

    # ---- queries ---------------------------------------------------------------------------

    async def get(self, principal: Principal, ticket_id: UUID) -> TicketView:
        async with self._uow(principal.tenant_id) as uow:
            ticket = await self._visible(TicketRepository(uow.session), principal, ticket_id)
            return await self._with_clocks(uow.session, ticket)

    async def list_tickets(
        self,
        principal: Principal,
        *,
        descending: bool,
        cursor: str | None,
        limit: int,
        assignee_id: UUID | None,
        state: TicketState | None,
        priority: TicketPriority | None,
        category: TicketCategory | None,
    ) -> tuple[list[TicketView], str | None]:
        own_only = principal.role is Role.REQUESTER
        query = fingerprint(
            resource="tickets",
            desc=descending,
            own=str(principal.user_id) if own_only else None,
            assignee=str(assignee_id) if assignee_id else None,
            state=state.value if state else None,
            priority=priority.value if priority else None,
            category=category.value if category else None,
        )
        after = decode_time_id(self._cursors, cursor, query)
        async with self._uow(principal.tenant_id) as uow:
            rows = await TicketRepository(uow.session).list_page(
                descending=descending,
                after=after,
                limit=limit + 1,
                requester_id=principal.user_id if own_only else None,
                assignee_id=assignee_id,
                state=state,
                priority=priority,
                category=category,
            )
            page, extra = rows[:limit], rows[limit:]
            clocks = await self._sla.clocks_for(uow.session, [t.id for t in page])
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].created_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return [_to_view(t, clocks.get(t.id, [])) for t in page], next_cursor

    async def events(
        self, principal: Principal, ticket_id: UUID, *, cursor: str | None, limit: int
    ) -> tuple[list[TicketEventView], str | None]:
        query = fingerprint(resource="ticket-events", ticket=str(ticket_id))
        after = decode_time_id(self._cursors, cursor, query)
        async with self._uow(principal.tenant_id) as uow:
            repo = TicketRepository(uow.session)
            await self._visible(repo, principal, ticket_id)
            rows = await repo.list_events(ticket_id, after=after, limit=limit + 1)
        page, extra = rows[:limit], rows[limit:]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].occurred_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return [_event_view(e) for e in page], next_cursor

    async def comments(
        self, principal: Principal, ticket_id: UUID, *, cursor: str | None, limit: int
    ) -> tuple[list[CommentView], str | None]:
        public_only = principal.role is Role.REQUESTER
        query = fingerprint(resource="comments", ticket=str(ticket_id), public=public_only)
        after = decode_time_id(self._cursors, cursor, query)
        async with self._uow(principal.tenant_id) as uow:
            repo = TicketRepository(uow.session)
            await self._visible(repo, principal, ticket_id)
            rows = await repo.list_comments(
                ticket_id, public_only=public_only, after=after, limit=limit + 1
            )
        page, extra = rows[:limit], rows[limit:]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].created_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return [_comment_view(c) for c in page], next_cursor

    async def attachments(
        self, principal: Principal, ticket_id: UUID, *, cursor: str | None, limit: int
    ) -> tuple[list[AttachmentView], str | None]:
        query = fingerprint(resource="attachments", ticket=str(ticket_id))
        after = decode_time_id(self._cursors, cursor, query)
        async with self._uow(principal.tenant_id) as uow:
            repo = TicketRepository(uow.session)
            await self._visible(repo, principal, ticket_id)
            rows = await repo.list_attachments(ticket_id, after=after, limit=limit + 1)
        page, extra = rows[:limit], rows[limit:]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].created_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return [_attachment_view(a) for a in page], next_cursor


def _event_view(row: TicketEvent) -> TicketEventView:
    return TicketEventView(
        id=row.id,
        from_state=row.from_state,
        to_state=row.to_state,
        actor_id=row.actor_id,
        reason=row.reason,
        occurred_at=row.occurred_at,
    )


def _comment_view(row: Comment) -> CommentView:
    return CommentView(
        id=row.id,
        ticket_id=row.ticket_id,
        author_id=row.author_id,
        body=row.body,
        visibility=row.visibility,
        created_at=row.created_at,
    )


def _attachment_view(row: AttachmentMeta) -> AttachmentView:
    return AttachmentView(
        id=row.id,
        ticket_id=row.ticket_id,
        uploaded_by=row.uploaded_by,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        storage_key=row.storage_key,
        created_at=row.created_at,
    )
