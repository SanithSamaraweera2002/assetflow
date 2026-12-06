"""Audit trail: write entries (inside the caller's transaction), list them, verify the chain."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.modules.audit.chain import genesis_hash, row_hash
from assetflow.platform.db.uow import UowFactory
from assetflow.platform.pagination import CursorCodec, InvalidCursorError, fingerprint

_BATCH = 1000


async def record(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | str,
    details: dict[str, Any] | None = None,
) -> None:
    """Append in the caller's transaction: the entry commits or rolls back with the change."""
    await session.execute(
        text(
            "INSERT INTO audit_log "
            "(tenant_id, actor_id, action, resource_type, resource_id, details)"
            " VALUES (:t, :a, :action, :rt, :rid, CAST(:d AS jsonb))"
        ),
        {
            "t": tenant_id,
            "a": actor_id,
            "action": action,
            "rt": resource_type,
            "rid": str(resource_id),
            "d": json.dumps(details or {}),
        },
    )


@dataclass(frozen=True, slots=True)
class AuditEntry:
    seq: int
    id: UUID
    occurred_at: datetime
    actor_id: UUID | None
    action: str
    resource_type: str
    resource_id: str
    details: dict[str, Any]


@dataclass(frozen=True, slots=True)
class VerifyResult:
    ok: bool
    checked: int
    first_broken_seq: int | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Anchor:
    """A tenant's newest chain link: small enough to keep where the database cannot reach."""

    tenant_id: UUID
    seq: int
    row_hash: str  # hex
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class AnchorCheck:
    tenant_id: UUID
    seq: int
    ok: bool
    reason: str | None = None


class AuditService:
    def __init__(self, *, uow_factory: UowFactory, cursors: CursorCodec) -> None:
        self._uow = uow_factory
        self._cursors = cursors

    async def list(
        self,
        tenant_id: UUID,
        *,
        descending: bool,
        cursor: str | None,
        limit: int,
        resource_type: str | None,
        resource_id: str | None,
    ) -> tuple[list[AuditEntry], str | None]:
        query = fingerprint(resource="audit", desc=descending, rt=resource_type, rid=resource_id)
        after: int | None = None
        if cursor is not None:
            values = self._cursors.decode(cursor, query=query)
            try:
                after = int(values[0])
            except (IndexError, ValueError) as exc:
                raise InvalidCursorError("malformed cursor values") from exc
        where = ["tenant_id = :t"]
        params: dict[str, Any] = {"t": tenant_id, "limit": limit + 1}
        if resource_type is not None:
            where.append("resource_type = :rt")
            params["rt"] = resource_type
        if resource_id is not None:
            where.append("resource_id = :rid")
            params["rid"] = resource_id
        if after is not None:
            where.append("seq < :after" if descending else "seq > :after")
            params["after"] = after
        order = "DESC" if descending else "ASC"
        sql = (
            "SELECT seq, id, occurred_at, actor_id, action, resource_type, resource_id, "  # noqa: S608  # nosec B608 - fixed fragments, values are bound
            f"details::text AS details FROM audit_log WHERE {' AND '.join(where)} "
            f"ORDER BY seq {order} LIMIT :limit"
        )
        async with self._uow(tenant_id) as uow:
            rows = (await uow.session.execute(text(sql), params)).all()
        page, extra = rows[:limit], rows[limit:]
        entries = [
            AuditEntry(
                seq=r.seq,
                id=r.id,
                occurred_at=r.occurred_at,
                actor_id=r.actor_id,
                action=r.action,
                resource_type=r.resource_type,
                resource_id=r.resource_id,
                details=json.loads(r.details),
            )
            for r in page
        ]
        next_cursor = (
            self._cursors.encode(query=query, values=[str(entries[-1].seq)]) if extra else None
        )
        return entries, next_cursor

    async def verify(
        self, tenant_id: UUID, *, from_seq: int = 1, to_seq: int | None = None
    ) -> VerifyResult:
        """Recompute every hash in Python and compare with what the database stored."""
        checked = 0
        async with self._uow(tenant_id) as uow:
            session = uow.session
            expected_prev: bytes | None = None
            if from_seq <= 1:
                expected_prev = genesis_hash(tenant_id)
            else:
                previous = (
                    await session.execute(
                        text("SELECT row_hash FROM audit_log WHERE tenant_id = :t AND seq = :s"),
                        {"t": tenant_id, "s": from_seq - 1},
                    )
                ).first()
                expected_prev = bytes(previous.row_hash) if previous else None
            last_seq = max(from_seq, 1) - 1
            while True:
                rows = (
                    await session.execute(
                        text(
                            "SELECT seq, actor_id, action, resource_type, resource_id, "
                            "details::text AS details, prev_hash, row_hash, "
                            "(extract(epoch from occurred_at) * 1000000)::bigint AS us "
                            "FROM audit_log WHERE tenant_id = :t AND seq > :after "
                            "AND seq <= coalesce(:to, 9223372036854775807) ORDER BY seq LIMIT :n"
                        ),
                        {"t": tenant_id, "after": last_seq, "to": to_seq, "n": _BATCH},
                    )
                ).all()
                if not rows:
                    break
                for row in rows:
                    problem = _check_row(tenant_id, row, last_seq, expected_prev)
                    if problem is not None:
                        return VerifyResult(False, checked, row.seq, problem)
                    expected_prev = bytes(row.row_hash)
                    last_seq = row.seq
                    checked += 1
        return VerifyResult(True, checked)

    async def tenant_ids(self) -> Sequence[UUID]:
        async with self._uow(None) as uow:
            rows = (await uow.session.execute(text("SELECT af_tenant_ids() AS id"))).all()
        return [r.id for r in rows]

    async def anchor(self, tenant_id: UUID) -> Anchor | None:
        """Latest (seq, row_hash) of a tenant's chain, or None when it has no entries yet."""
        async with self._uow(tenant_id) as uow:
            row = (
                await uow.session.execute(
                    text(
                        "SELECT seq, row_hash, occurred_at FROM audit_log "
                        "WHERE tenant_id = :t ORDER BY seq DESC LIMIT 1"
                    ),
                    {"t": tenant_id},
                )
            ).first()
        if row is None:
            return None
        return Anchor(tenant_id, row.seq, bytes(row.row_hash).hex(), row.occurred_at)

    async def anchors(self) -> Sequence[Anchor]:
        found = [await self.anchor(t) for t in await self.tenant_ids()]
        return [a for a in found if a is not None]

    async def check_anchor(self, tenant_id: UUID, seq: int, row_hash: str) -> AnchorCheck:
        """The stored chain must still contain the anchored link, and be intact up to it."""
        async with self._uow(tenant_id) as uow:
            row = (
                await uow.session.execute(
                    text("SELECT row_hash FROM audit_log WHERE tenant_id = :t AND seq = :s"),
                    {"t": tenant_id, "s": seq},
                )
            ).first()
        if row is None:
            return AnchorCheck(tenant_id, seq, False, "anchored entry is missing (log truncated)")
        if bytes(row.row_hash).hex() != row_hash:
            return AnchorCheck(tenant_id, seq, False, "anchored entry was rewritten")
        chain = await self.verify(tenant_id, to_seq=seq)
        if not chain.ok:
            return AnchorCheck(tenant_id, seq, False, f"chain broken at {chain.first_broken_seq}")
        return AnchorCheck(tenant_id, seq, True)


def _check_row(tenant_id: UUID, row: Any, last_seq: int, expected_prev: bytes | None) -> str | None:
    if row.seq != last_seq + 1:
        return "gap in sequence"
    prev = bytes(row.prev_hash)
    if expected_prev is not None and prev != expected_prev:
        return "prev_hash does not match the previous row"
    recomputed = row_hash(
        prev,
        tenant_id=tenant_id,
        seq=row.seq,
        occurred_us=row.us,
        actor_id=row.actor_id,
        action=row.action,
        resource_type=row.resource_type,
        resource_id=row.resource_id,
        details_text=row.details,
    )
    if recomputed != bytes(row.row_hash):
        return "row_hash does not match the row contents"
    return None
