"""Queries for ticket tables. All run inside a tenant-bound transaction (RLS)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, text, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.modules.tickets.domain import (
    AssigneeRequiredError,
    CommentVisibility,
    InvalidReferenceError,
    TicketCategory,
    TicketPriority,
    TicketState,
)
from assetflow.modules.tickets.persistence import AttachmentMeta, Comment, Ticket, TicketEvent

_FK_FIELDS = {
    "tickets_tenant_id_requester_id_fkey": "requester_id",
    "tickets_tenant_id_assignee_id_fkey": "assignee_id",
    "tickets_tenant_id_asset_id_fkey": "asset_id",
    "tickets_tenant_id_team_id_fkey": "team_id",
}


def _translate(exc: IntegrityError) -> Exception | None:
    message = str(exc.orig)
    for constraint, field in _FK_FIELDS.items():
        if constraint in message:
            return InvalidReferenceError(field)
    if "ck_tickets_assignee" in message:
        return AssigneeRequiredError()
    return None


class TicketRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_number(self, tenant_id: UUID) -> int:
        result = await self._session.execute(
            text(
                "INSERT INTO ticket_counters (tenant_id, last_number) VALUES (:t, 1) "
                "ON CONFLICT (tenant_id) DO UPDATE "
                "SET last_number = ticket_counters.last_number + 1 RETURNING last_number"
            ),
            {"t": tenant_id},
        )
        return int(result.scalar_one())

    async def add(
        self,
        *,
        tenant_id: UUID,
        number: int,
        requester_id: UUID,
        asset_id: UUID | None,
        team_id: UUID | None,
        title: str,
        description: str,
        category: TicketCategory,
        priority: TicketPriority,
    ) -> Ticket:
        ticket = Ticket(
            tenant_id=tenant_id,
            number=number,
            requester_id=requester_id,
            asset_id=asset_id,
            team_id=team_id,
            title=title,
            description=description,
            category=category,
            priority=priority,
        )
        self._session.add(ticket)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            translated = _translate(exc)
            if translated is not None:
                raise translated from exc
            raise
        await self._session.refresh(ticket)
        return ticket

    async def get(self, ticket_id: UUID) -> Ticket | None:
        return await self._session.get(Ticket, ticket_id)

    async def get_for_update(self, ticket_id: UUID) -> Ticket | None:
        result = await self._session.execute(
            select(Ticket)
            .where(Ticket.id == ticket_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def update_fields(
        self, ticket_id: UUID, expected_version: int, changes: dict[str, object]
    ) -> Ticket | None:
        try:
            result = await self._session.execute(
                update(Ticket)
                .where(Ticket.id == ticket_id, Ticket.version == expected_version)
                .values(**changes, version=Ticket.version + 1, updated_at=text("now()"))
                .returning(Ticket)
                .execution_options(populate_existing=True)
            )
        except IntegrityError as exc:
            translated = _translate(exc)
            if translated is not None:
                raise translated from exc
            raise
        return result.scalar_one_or_none()

    async def set_state(
        self,
        ticket_id: UUID,
        to_state: TicketState,
        *,
        assignee_id: UUID | None,
        now: datetime,
    ) -> Ticket:
        values: dict[str, object] = {"state": to_state}
        if assignee_id is not None:
            values["assignee_id"] = assignee_id
        if to_state is TicketState.RESOLVED:
            values["resolved_at"] = now
        if to_state is TicketState.CLOSED:
            values["closed_at"] = now
        result = await self._session.execute(
            update(Ticket)
            .where(Ticket.id == ticket_id)
            .values(**values, version=Ticket.version + 1, updated_at=text("now()"))
            .returning(Ticket)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()

    async def list_page(
        self,
        *,
        descending: bool,
        after: tuple[datetime, UUID] | None,
        limit: int,
        requester_id: UUID | None,
        assignee_id: UUID | None,
        state: TicketState | None,
        priority: TicketPriority | None,
        category: TicketCategory | None,
    ) -> list[Ticket]:
        stmt = select(Ticket)
        if requester_id is not None:
            stmt = stmt.where(Ticket.requester_id == requester_id)
        if assignee_id is not None:
            stmt = stmt.where(Ticket.assignee_id == assignee_id)
        if state is not None:
            stmt = stmt.where(Ticket.state == state)
        if priority is not None:
            stmt = stmt.where(Ticket.priority == priority)
        if category is not None:
            stmt = stmt.where(Ticket.category == category)
        key = tuple_(Ticket.created_at, Ticket.id)
        if after is not None:
            stmt = stmt.where(key < after if descending else key > after)
        order = (
            (Ticket.created_at.desc(), Ticket.id.desc())
            if descending
            else (Ticket.created_at, Ticket.id)
        )
        result = await self._session.execute(stmt.order_by(*order).limit(limit))
        return list(result.scalars())

    async def add_event(
        self,
        *,
        tenant_id: UUID,
        ticket_id: UUID,
        from_state: TicketState | None,
        to_state: TicketState,
        actor_id: UUID,
        reason: str | None,
    ) -> None:
        self._session.add(
            TicketEvent(
                tenant_id=tenant_id,
                ticket_id=ticket_id,
                from_state=from_state,
                to_state=to_state,
                actor_id=actor_id,
                reason=reason,
            )
        )
        await self._session.flush()

    async def list_events(
        self, ticket_id: UUID, *, after: tuple[datetime, UUID] | None, limit: int
    ) -> list[TicketEvent]:
        stmt = select(TicketEvent).where(TicketEvent.ticket_id == ticket_id)
        if after is not None:
            stmt = stmt.where(tuple_(TicketEvent.occurred_at, TicketEvent.id) < after)
        result = await self._session.execute(
            stmt.order_by(TicketEvent.occurred_at.desc(), TicketEvent.id.desc()).limit(limit)
        )
        return list(result.scalars())

    async def add_comment(
        self,
        *,
        tenant_id: UUID,
        ticket_id: UUID,
        author_id: UUID,
        body: str,
        visibility: CommentVisibility,
    ) -> Comment:
        comment = Comment(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            author_id=author_id,
            body=body,
            visibility=visibility,
        )
        self._session.add(comment)
        await self._session.flush()
        await self._session.refresh(comment)
        return comment

    async def list_comments(
        self,
        ticket_id: UUID,
        *,
        public_only: bool,
        after: tuple[datetime, UUID] | None,
        limit: int,
    ) -> list[Comment]:
        stmt = select(Comment).where(Comment.ticket_id == ticket_id)
        if public_only:
            stmt = stmt.where(Comment.visibility == CommentVisibility.PUBLIC)
        if after is not None:
            stmt = stmt.where(tuple_(Comment.created_at, Comment.id) > after)
        result = await self._session.execute(
            stmt.order_by(Comment.created_at, Comment.id).limit(limit)
        )
        return list(result.scalars())

    async def add_attachment(
        self,
        *,
        tenant_id: UUID,
        ticket_id: UUID,
        uploaded_by: UUID,
        filename: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        storage_key: str,
    ) -> AttachmentMeta:
        row = AttachmentMeta(
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            uploaded_by=uploaded_by,
            filename=filename,
            content_type=content_type,
            size_bytes=size_bytes,
            sha256=sha256,
            storage_key=storage_key,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return row

    async def list_attachments(
        self, ticket_id: UUID, *, after: tuple[datetime, UUID] | None, limit: int
    ) -> list[AttachmentMeta]:
        stmt = select(AttachmentMeta).where(AttachmentMeta.ticket_id == ticket_id)
        if after is not None:
            stmt = stmt.where(tuple_(AttachmentMeta.created_at, AttachmentMeta.id) > after)
        result = await self._session.execute(
            stmt.order_by(AttachmentMeta.created_at, AttachmentMeta.id).limit(limit)
        )
        return list(result.scalars())
