"""Python implementation of the audit hash chain (the database trigger is the writer)."""

import hashlib
from uuid import UUID


def genesis_hash(tenant_id: UUID) -> bytes:
    return hashlib.sha256(f"assetflow-genesis|{tenant_id}".encode()).digest()


def row_hash(
    prev_hash: bytes,
    *,
    tenant_id: UUID,
    seq: int,
    occurred_us: int,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: str,
    details_text: str,
) -> bytes:
    canonical = "|".join(
        [
            str(tenant_id),
            str(seq),
            str(occurred_us),
            str(actor_id) if actor_id else "",
            action,
            resource_type,
            resource_id,
            details_text,
        ]
    )
    return hashlib.sha256(prev_hash + canonical.encode()).digest()
