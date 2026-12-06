"""Idempotency keys, claimed inside the work's transaction: a retry replays or re-runs."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import BaseModel, TypeAdapter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class IdempotencyKeyReuseError(Exception):
    """The key was already used for a different request."""


class IdempotencyInProgressError(Exception):
    """The key exists without a stored response (a crashed or concurrent first attempt)."""


@dataclass(frozen=True, slots=True)
class IdempotencyRequest:
    key: UUID
    request_hash: bytes


@dataclass(frozen=True, slots=True)
class StoredResponse:
    status_code: int
    body: dict[str, Any]


def hash_request(method: str, path: str, body: Any) -> bytes:
    canonical = json.dumps(
        {"m": method.upper(), "p": path, "b": body},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode()).digest()


async def claim(
    session: AsyncSession, tenant_id: UUID, actor_id: UUID, request: IdempotencyRequest
) -> StoredResponse | None:
    """None: first use, go ahead. Otherwise the stored response of the earlier identical request."""
    inserted = await session.execute(
        text(
            "INSERT INTO idempotency_keys "
            "(tenant_id, actor_id, key, request_hash, response_code, response_body) "
            "VALUES (:t, :a, :k, :h, 0, '{}'::jsonb) ON CONFLICT DO NOTHING RETURNING 1"
        ),
        {"t": tenant_id, "a": actor_id, "k": request.key, "h": request.request_hash},
    )
    if inserted.first() is not None:
        return None
    row = (
        await session.execute(
            text(
                "SELECT request_hash, response_code, response_body::text AS body "
                "FROM idempotency_keys WHERE tenant_id = :t AND actor_id = :a AND key = :k"
            ),
            {"t": tenant_id, "a": actor_id, "k": request.key},
        )
    ).one()
    if bytes(row.request_hash) != request.request_hash:
        raise IdempotencyKeyReuseError
    if row.response_code == 0:
        raise IdempotencyInProgressError
    return StoredResponse(row.response_code, json.loads(row.body))


async def complete(
    session: AsyncSession,
    tenant_id: UUID,
    actor_id: UUID,
    request: IdempotencyRequest,
    response: StoredResponse,
) -> None:
    await session.execute(
        text(
            "UPDATE idempotency_keys SET response_code = :c, response_body = CAST(:b AS jsonb) "
            "WHERE tenant_id = :t AND actor_id = :a AND key = :k"
        ),
        {
            "c": response.status_code,
            "b": json.dumps(response.body),
            "t": tenant_id,
            "a": actor_id,
            "k": request.key,
        },
    )


@dataclass(frozen=True, slots=True)
class Idempotent[V]:
    value: V
    status_code: int
    replayed: bool


async def run_idempotent[V: BaseModel](
    session: AsyncSession,
    tenant_id: UUID,
    actor_id: UUID,
    idem: IdempotencyRequest | None,
    *,
    status_code: int,
    adapter: TypeAdapter[V],
    work: Callable[[], Awaitable[V]],
) -> Idempotent[V]:
    """Claim the key, run the work, store the response: all in the caller's transaction.

    A failure rolls the claim back too, so errors are never cached and a retry re-executes.
    """
    if idem is not None:
        stored = await claim(session, tenant_id, actor_id, idem)
        if stored is not None:
            return Idempotent(adapter.validate_python(stored.body), stored.status_code, True)
    value = await work()
    if idem is not None:
        body: dict[str, Any] = adapter.dump_python(value, mode="json")
        await complete(session, tenant_id, actor_id, idem, StoredResponse(status_code, body))
    return Idempotent(value, status_code, False)
