# 03 — Design Patterns

For each: where it lives, why, and what the alternative would have cost. Patterns are used only where they remove a real problem; "not used" items are listed at the end.

| Pattern | Where | Why | Alternative and its cost |
|---|---|---|---|
| **Repository** | `modules/*/repository.py`, one per aggregate | Isolates SQLAlchemy from services; services test against an in-memory fake for unit tests and the real repo in integration tests; query-budget tests target repositories | Services issuing ORM queries directly: SQL spread over the codebase, N+1 harder to find, no seam for tests |
| **Unit of Work** | `platform/db/uow.py`, async context manager wrapping one `AsyncSession` transaction | One transaction per request/job; sets `app.tenant_id` (RLS), collects domain events, writes outbox + audit rows before `COMMIT`; guarantees atomicity | Per-repository commits: partial writes, events lost on failure, tenant context forgotten |
| **Service layer** | `modules/*/service.py` | Use-case orchestration (authorise → load → domain call → persist → events). Routers stay thin; the same service serves HTTP, worker jobs and CLI | Fat routers: logic duplicated between HTTP and jobs, untestable without HTTP |
| **Domain model + state machine** | `modules/assets/domain`, `modules/tickets/domain` | Rules (transitions, guards, invariants) as pure Python; property-testable with no DB (ADR-0012) | Anemic models + rules in services/SQL only: rules scattered, DB-only enforcement is hard to unit test |
| **Strategy** | `triage/providers/`: `GeminiProvider`, `RulesProvider`, `MockProvider` behind `TriageProvider` | Swap or fall back at runtime by config or on failure; same eval harness runs all | `if provider == "gemini"` branches: closed for extension, harness not reusable |
| **Adapter** | `triage/providers/gemini.py`, Redis client wrapper, clock, ID generator | Translate external API shapes/errors to our ports; confine vendor SDK imports to one file (enforced by import-linter) | SDK types leaking into domain: vendor upgrade breaks core code |
| **Transactional Outbox** | `platform/outbox` + `outbox_events` table | Atomic state change + event; no dual write (ADR-0008) | Publish after commit: lost events; publish before: phantom events |
| **Idempotent consumer** | `platform/outbox/consumer.py`, `processed_events` | At-least-once delivery becomes exactly-once effect | Hoping retries are rare: duplicate notifications, double refresh |
| **Dependency Injection** | FastAPI `Depends` for session/UoW, actor, policy, settings; `lifespan` builds pools and clients, stored on `app.state` | Test overrides (`dependency_overrides`), no globals, explicit lifecycle | Module-level singletons: import-time side effects, hard-to-reset state in tests |
| **CQRS-lite** | `reporting` module reads `rpt_*` tables fed by events/jobs; commands use the domain model | Read shape differs from write shape; keeps heavy aggregates off the hot write path (ADR-0014) | Same model for both: complex ORM joins on every dashboard load. Full CQRS/event sourcing: unjustified at this scale |
| **Policy (specification-style)** | `platform/policy` | One reviewable authorisation table; also yields SQL filters (ADR-0006) | Inline role checks: gaps found only by pen-test |
| **Circuit breaker + retry with jitter** | `platform/resilience`, wrapped around Gemini and Redis calls | Fail fast and recover; protects worker and quota | Plain retries: retry storms, burn quota |
| **Token bucket / sliding window** | `platform/ratelimit` Lua script | Atomic across processes; fairness per user/IP (ADR-0007) | In-process counters: wrong with >1 worker |
| **Hash chain (Merkle-style linked list)** | `audit` module + DB trigger | Tamper evidence (ADR-0011) | Plain log table: silent edits |
| **Optimistic locking** | `version` column + `If-Match` | Lost-update prevention without holding locks (ADR-0015) | Last-write-wins: silent data loss; row locks: contention and deadlocks |
| **Factory / Builder (tests)** | `tests/factories` (polyfactory-style) | Valid aggregates in one line, Hypothesis strategies compose them | Fixtures with raw dicts: brittle |
| **Ports & Adapters (hexagonal) at module edges** | `api.py` public interface per module; ports for clock, IDs, LLM, mail | Boundary enforceability and extraction path (ADR-0001) | Direct cross-module imports: coupling |

## Deliberately not used
- **Event sourcing:** history tables + audit + outbox give the needed traceability; replaying aggregates adds schema-evolution and snapshot cost for no stated requirement.
- **Generic repository base with `get/list/add` for everything:** hides the whitelisted, indexed queries we want explicit.
- **Active Record ORM models as domain entities:** ORM models stay in `persistence`, mapped to domain objects, so domain tests need no database.
- **Service locator / global container:** DI via `Depends` is enough.
