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
- **Outbox:** `outbox_events(id, tenant_id, aggregate_type, aggregate_id, type, payload, created_at, published_at)` written in the *same transaction* as the state change. A relay job polls unpublished rows with `FOR UPDATE SKIP LOCKED` in batches, defers one Procrastinate job per `(event, consumer)` and marks the event published, all in one transaction.
- **Delivery:** at-least-once. **Consumers are idempotent:** each handler inserts `(consumer, event_id)` into `processed_events` (PK) inside its own transaction; a unique violation means "already done, ack".
- **Retries:** exponential backoff with full jitter, max attempts per consumer; after exhaustion the job's failure hook inserts into `dead_letter(…, error, payload, failed_at)` and emits a metric. A CLI command replays dead letters.
- **Ordering:** guaranteed only per aggregate (job lock key = `aggregate_id`); consumers must tolerate reordering across aggregates.
- **Shutdown:** worker handles SIGTERM, finishes current job, releases locks.

## Consequences
- One durable system (Postgres) carries data, events and jobs; backups cover all of it.
- Exactly-once *effect* comes from at-least-once + idempotency, which is the defensible claim (exactly-once delivery is not claimed).
- Polling adds ≤ ~1 s latency; `LISTEN/NOTIFY` wake-ups reduce it (Procrastinate supports it).

## Trade-offs
Postgres as a queue tops out around thousands of jobs/s; at 100× scale move the relay target to Kafka/SQS without changing producers (the outbox is the seam). Procrastinate is smaller than Celery's ecosystem; it uses psycopg 3, so we run two PG drivers (ADR-0002).
