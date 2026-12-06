"""Transactional outbox: events are written in the same transaction as the state change."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def enqueue(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    aggregate_type: str,
    aggregate_id: UUID,
    type_: str,
    payload: dict[str, Any],
) -> None:
    """Append an event; it becomes visible to the relay only if the caller's transaction commits."""
    await session.execute(
        text(
            "INSERT INTO outbox_events (tenant_id, aggregate_type, aggregate_id, type, payload) "
            "VALUES (:t, :at, :aid, :type, CAST(:p AS jsonb))"
        ),
        {
            "t": tenant_id,
            "at": aggregate_type,
            "aid": aggregate_id,
            "type": type_,
            "p": json.dumps(payload, default=str),
        },
    )
