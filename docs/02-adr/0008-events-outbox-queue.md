# ADR-0008: Transactional outbox + Postgres-backed queue

**Status:** Accepted

## Context
State changes must trigger side effects (audit-adjacent notifications, cache invalidation, triage, report refresh) without dual-write inconsistency: "DB committed but event lost" or "event sent but tx rolled back". Background work needs retries, backoff with jitter and a dead-letter table.

## Options
1. Publish to a broker inside the request: dual-write problem.
2. Celery/RabbitMQ: mature, heavy, separate durability story.
3. arq (Redis): simple, but only maintained (not developed) and Redis durability is weaker than Postgres.
4. **Outbox table + Procrastinate (jobs stored in Postgres).**
5. CDC (Debezium): overkill here.

## Decision
Option 4.
- **Outbox:** `outbox_events(id, tenant_id, aggregate_type, aggregate_id, type, payload, created_at, published_at)` written in the *same transaction* as the state change. The relay (a loop inside the worker process) reads a batch of unpublished events through a `SECURITY DEFINER` function, because it has no tenant to bind and the app role cannot bypass row-level security; it defers one Procrastinate job per event and only then marks the batch published. A crash between the two re-defers the batch, which is safe because consumers are idempotent. With a single worker this needs no row locking; running several relays would need `SKIP LOCKED` in the claim function.
- **Delivery:** at-least-once. **Consumers are idempotent:** each handler inserts `(consumer, event_id)` into `processed_events` (PK) inside its own transaction; a unique violation means "already done, ack".
- **Retries:** exponential backoff (2 s base, doubling, ±25 % jitter), six attempts per job. After exhaustion the Procrastinate job stays in the `failed` state: that is the dead letter, visible in `procrastinate_jobs` and retryable by hand, so there is no separate table.
- **Ordering:** guaranteed only per aggregate (job lock key = `aggregate_id`); consumers must tolerate reordering across aggregates.
- **Shutdown:** worker handles SIGTERM, finishes current job, releases locks.

## Consequences
- One durable system (Postgres) carries data, events and jobs; backups cover all of it.
- Exactly-once *effect* comes from at-least-once + idempotency, which is the defensible claim (exactly-once delivery is not claimed).
- Polling adds ≤ ~1 s latency; `LISTEN/NOTIFY` wake-ups reduce it (Procrastinate supports it).

## Trade-offs
Postgres as a queue tops out around thousands of jobs/s; at 100× scale move the relay target to Kafka/SQS without changing producers (the outbox is the seam). Procrastinate is smaller than Celery's ecosystem; it uses psycopg 3, so we run two PG drivers (ADR-0002).
