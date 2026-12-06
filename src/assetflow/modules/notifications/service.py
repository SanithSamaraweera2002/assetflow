"""In-app notifications: turn domain events into per-user messages (idempotent per event)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.platform.db.uow import UowFactory
from assetflow.platform.pagination import CursorCodec, decode_time_id, fingerprint

CONSUMER = "notifications"


class NotificationView(BaseModel):
    id: UUID
    kind: str
    ticket_id: UUID | None
    message: str
    created_at: datetime
    read_at: datetime | None


@dataclass(frozen=True, slots=True)
class _Message:
    user_id: str
    text: str


def _unique(*ids: str | None, skip: str | None) -> list[str]:
    seen: list[str] = []
    for value in ids:
        if value and value != skip and value not in seen:
            seen.append(value)
    return seen


def messages_for(type_: str, payload: dict[str, Any]) -> list[_Message]:
    """Who hears about an event, and what they are told. Pure, so it is easy to test."""
    number, title = payload.get("number", "?"), payload.get("title", "")
    requester, assignee = payload.get("requester_id"), payload.get("assignee_id")
    actor = payload.get("actor_id")
    if type_ == "ticket.created":
        return [_Message(u, f"{number} received: {title}") for u in _unique(requester, skip=None)]
    if type_ == "ticket.transitioned":
        text_ = f"{number} moved from {payload.get('from_state')} to {payload.get('to_state')}"
        return [_Message(u, text_) for u in _unique(requester, assignee, skip=actor)]
    if type_ == "ticket.assigned":
        out = [
            _Message(u, f"You were assigned {number}: {title}")
            for u in _unique(assignee, skip=actor)
        ]
        out += [_Message(u, f"{number} now has an owner") for u in _unique(requester, skip=actor)]
        return out
    if type_ == "ticket.commented":
        recipients = (
            _unique(requester, assignee, skip=actor)
            if payload.get("visibility") == "public"
            else _unique(assignee, skip=actor)
        )
        return [_Message(u, f"New comment on {number}") for u in recipients]
    if type_ == "sla.breached":
        who = _unique(assignee, skip=None)
        return [
            _Message(u, f"SLA {payload.get('target')} target breached for {number}") for u in who
        ]
    return []


class NotificationService:
    def __init__(self, *, uow_factory: UowFactory, cursors: CursorCodec) -> None:
        self._uow = uow_factory
        self._cursors = cursors

    @staticmethod
    async def handle(
        session: AsyncSession, tenant_id: UUID, event_id: UUID, type_: str, payload: dict[str, Any]
    ) -> int:
        """Insert this event's notifications; the (user, event) key makes replays harmless."""
        created = 0
        ticket_id = payload.get("ticket_id")
        for message in messages_for(type_, payload):
            result = await session.execute(
                text(
                    "INSERT INTO notifications "
                    "(tenant_id, user_id, event_id, kind, ticket_id, message) "
                    "VALUES (:t, :u, :e, :k, :tk, :m) ON CONFLICT (user_id, event_id) DO NOTHING"
                ),
                {
                    "t": tenant_id,
                    "u": UUID(message.user_id),
                    "e": event_id,
                    "k": type_,
                    "tk": UUID(ticket_id) if ticket_id else None,
                    "m": message.text[:500],
                },
            )
            created += result.rowcount  # type: ignore[attr-defined]
        return created

    async def list(
        self,
        tenant_id: UUID,
        user_id: UUID,
        *,
        unread_only: bool,
        cursor: str | None,
        limit: int,
    ) -> tuple[list[NotificationView], str | None]:
        query = fingerprint(resource="notifications", user=str(user_id), unread=unread_only)
        after = decode_time_id(self._cursors, cursor, query)
        sql = (
            "SELECT id, kind, ticket_id, message, created_at, read_at FROM notifications "  # noqa: S608  # nosec B608
            "WHERE user_id = :u"
            + (" AND read_at IS NULL" if unread_only else "")
            + (" AND (created_at, id) < (:ca, :ci)" if after else "")
            + " ORDER BY created_at DESC, id DESC LIMIT :n"
        )
        params: dict[str, Any] = {"u": user_id, "n": limit + 1}
        if after:
            params.update(ca=after[0], ci=after[1])
        async with self._uow(tenant_id) as uow:
            rows = (await uow.session.execute(text(sql), params)).all()
        page, extra = rows[:limit], rows[limit:]
        views = [
            NotificationView(
                id=r.id,
                kind=r.kind,
                ticket_id=r.ticket_id,
                message=r.message,
                created_at=r.created_at,
                read_at=r.read_at,
            )
            for r in page
        ]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[views[-1].created_at.isoformat(), str(views[-1].id)]
            )
            if extra
            else None
        )
        return views, next_cursor

    async def mark_read(self, tenant_id: UUID, user_id: UUID, notification_id: UUID) -> bool:
        async with self._uow(tenant_id) as uow:
            result = await uow.session.execute(
                text(
                    "UPDATE notifications SET read_at = coalesce(read_at, now()) "
                    "WHERE id = :id AND user_id = :u"
                ),
                {"id": notification_id, "u": user_id},
            )
            return bool(result.rowcount)  # type: ignore[attr-defined]
