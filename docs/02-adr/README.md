# Architecture Decision Records

Format: Context · Options considered · Decision · Consequences · Trade-offs. Status values: Accepted, Superseded.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-modular-monolith.md) | Modular monolith over microservices | Accepted |
| [0002](0002-runtime-stack-and-async.md) | Runtime stack, versions, async end to end | Accepted |
| [0003](0003-id-strategy.md) | UUIDv7 primary keys + human ticket numbers | Accepted |
| [0004](0004-pagination.md) | Keyset pagination with signed cursors | Accepted |
| [0005](0005-authentication.md) | EdDSA JWT access + rotating refresh with reuse detection | Accepted |
| [0006](0006-authorization.md) | RBAC + ABAC in one policy layer | Accepted |
| [0007](0007-caching.md) | Redis cache-aside, ETags, stampede protection | Accepted |
| [0008](0008-events-outbox-queue.md) | Transactional outbox + Postgres-backed queue | Accepted |
| [0009](0009-llm-integration.md) | LLM triage: adapter, guardrails, fallback | Accepted |
| [0010](0010-multi-tenancy-rls.md) | Multi-tenancy with PostgreSQL RLS | Accepted |
| [0011](0011-audit-log-hash-chain.md) | Hash-chained audit log | Accepted |
| [0012](0012-state-machine-three-levels.md) | State machines enforced in domain, API and DB | Accepted |
| [0013](0013-sla-engine.md) | Business-hours SLA engine | Accepted |
| [0014](0014-reporting-read-models.md) | CQRS-lite reporting with RLS-safe summary tables | Accepted |
| [0015](0015-concurrency-and-idempotency.md) | Optimistic concurrency and idempotency keys | Accepted |
| [0016](0016-frontend-stack.md) | Frontend stack and TypeScript pin | Accepted |
