"""ORM tables owned by the tickets module (schema is created by Alembic)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Integer, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from assetflow.modules.tickets.domain import (
    CommentVisibility,
    TicketCategory,
    TicketPriority,
    TicketState,
)
from assetflow.platform.db.base import Base

_NOW = text("now()")
_UUID_DEFAULT = text("uuidv7()")


def _enum[E: TicketState | TicketPriority | TicketCategory | CommentVisibility](
    cls: type[E], name: str
) -> SAEnum:
    return SAEnum(cls, name=name, values_callable=lambda e: [m.value for m in e], create_type=False)


_STATE = _enum(TicketState, "ticket_state")


class Ticket(Base):
    __tablename__ = "tickets"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    number: Mapped[int] = mapped_column(Integer)
    requester_id: Mapped[UUID]
    assignee_id: Mapped[UUID | None]
    asset_id: Mapped[UUID | None]
    team_id: Mapped[UUID | None]
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    category: Mapped[TicketCategory] = mapped_column(
        _enum(TicketCategory, "ticket_category"), server_default=text("'other'")
    )
    priority: Mapped[TicketPriority] = mapped_column(
        _enum(TicketPriority, "ticket_priority"), server_default=text("'medium'")
    )
    state: Mapped[TicketState] = mapped_column(_STATE, server_default=text("'new'"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class TicketEvent(Base):
    __tablename__ = "ticket_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    ticket_id: Mapped[UUID]
    from_state: Mapped[TicketState | None] = mapped_column(_STATE)
    to_state: Mapped[TicketState] = mapped_column(_STATE)
    actor_id: Mapped[UUID]
    reason: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    ticket_id: Mapped[UUID]
    author_id: Mapped[UUID]
    body: Mapped[str] = mapped_column(Text)
    visibility: Mapped[CommentVisibility] = mapped_column(
        _enum(CommentVisibility, "comment_visibility"), server_default=text("'public'")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class AttachmentMeta(Base):
    __tablename__ = "attachments_meta"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    ticket_id: Mapped[UUID]
    uploaded_by: Mapped[UUID]
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
