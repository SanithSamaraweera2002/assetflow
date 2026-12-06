# ADR-0015: Optimistic concurrency and idempotency keys

**Status:** Accepted

## Context
Two technicians may edit the same ticket; a client may retry a POST after a timeout. We must prevent lost updates and duplicate creates.

## Decision
**Optimistic concurrency:** every mutable aggregate has `version integer not null default 1`, incremented on each write (`UPDATE … SET version = version + 1 WHERE id = :id AND version = :expected`; zero rows → conflict). The API exposes it as a strong `ETag: "v7"`; `PATCH`, `PUT`, `DELETE` and transition endpoints **require `If-Match`** (missing → `428 Precondition Required`; stale → `412 Precondition Failed`, RFC 9457 body). The same ETag powers `If-None-Match` → `304` on reads (ADR-0007).

**Idempotency:** `POST` create and transition endpoints accept `Idempotency-Key` (UUID). Table `idempotency_keys(tenant_id, key, request_hash, status, response_code, response_body, created_at)`, unique on `(tenant_id, actor_id, key)`. Flow: insert key in the same transaction as the work; replay with the same key and same body hash returns the stored response; same key with a different body → `422`; concurrent in-flight duplicate → `409` with `Retry-After`. Keys expire after 24 h (purge job). Following the IETF draft semantics for the `Idempotency-Key` header.

## Consequences
No silent overwrites; safe client retries; tests cover double submit, race between two transitions, and retry after rollback.

## Trade-offs
Clients must carry `If-Match`; the SPA's TanStack Query layer stores ETags with entities. Pessimistic locking (`SELECT … FOR UPDATE`) is used only where a short critical section is unavoidable (ticket counter, audit chain), not for user-facing edits.
