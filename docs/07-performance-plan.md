# 07 — Performance Plan

Principle: every number here is a **hypothesis** until a k6 run and an `EXPLAIN` back it. Measured results are appended under §8 with before/after evidence. Nothing is "fast" by assertion.

## 1. SLOs (single API process, local Postgres 18 + Redis 8, k6 on the same host)

| Class | p50 | p95 | p99 | Error rate |
|---|---|---|---|---|
| Authenticated reads | 25 ms | 100 ms | 250 ms | < 0.1% |
| Writes (create/transition) | 40 ms | 150 ms | 400 ms | < 0.1% |
| Reports | 20 ms | 100 ms | 250 ms | < 0.1% |
| Login | — | 500 ms | 800 ms | < 0.1% |

Load model: 50 req/s sustained, 200 req/s peak, 90:10 read/write, dataset 50k assets / 100k tickets. Rationale for p95 = 100 ms reads: an indexed keyset query on this data should take single-digit ms in Postgres; the budget leaves room for auth, policy, serialisation and the event loop under contention. The numbers are revised, with reasons, if measurement disagrees.

## 2. Expected hot paths
1. **Ticket and asset lists** (keyset, filtered). Cost drivers: index choice, row width, serialisation.
2. **Token verification on every request.** Ed25519 verify is microseconds; key lookup is in-memory by `kid`.
3. **Policy + RLS context** (one `set_config` per transaction): measured overhead.
4. **Report endpoints:** single-row/summary reads + ETag.
5. **Ticket create:** ticket counter row lock + outbox insert + audit insert (advisory lock): the designed serialisation points; measured under concurrent creates per tenant.
6. **Login:** Argon2id by design, off-loop in a bounded pool; capacity = pool size ÷ hash time (stated and tested).

## 3. Database and connection pooling
- App pool: SQLAlchemy async pool, initial `pool_size=10`, `max_overflow=10`, `pool_pre_ping`, `pool_recycle=1800`, per-process. Sizing logic: connections ≈ (target concurrency × share of time spent in DB); Postgres `max_connections` budget = API procs × (size+overflow) + worker + migrations + headroom. Final numbers come from the load test, not this paragraph.
- `statement_timeout=5s`, `lock_timeout=2s`, `idle_in_transaction_session_timeout=15s` for the app role.
- Prepared-statement caching is on (asyncpg); if a pooler (PgBouncer, transaction mode) is introduced, the cache setting changes, noted in the runbook.
- **No N+1:** `selectinload`/explicit joins in repositories; `lazy="raise"` on relationships so accidental lazy loads fail loudly; query-budget tests (§6).
- Every index justified by `EXPLAIN (ANALYZE, BUFFERS)` saved to `docs/evidence/explain/<index>.txt` with before/after row counts and timings.

## 4. Caching (details in ADR-0007)

| Item | Key | TTL | Invalidated by | Stampede control |
|---|---|---|---|---|
| Report summaries | `af:{t}:rpt:{name}:{params}` | 60 s | `ReportRefreshed` event | single-flight + XFetch |
| Reference data (categories, calendars, policies) | `af:{t}:ref:{name}` | 300 s | admin update event | single-flight |
| Permission lookups | `af:{t}:perm:{user}` | 60 s | role/team change event | — |
| Entity reads | HTTP `ETag`/`304` | n/a | version bump | n/a |

Cache hit ratio, recompute count and lock waits are exported as metrics. A test asserts every event type that should invalidate does so.

## 5. Background work
LLM triage, report refresh, notifications and SLA sweeps run in the worker (ADR-0008). Retries: exponential backoff, full jitter, capped attempts, then the job stays failed (the dead letter). Queue lag (oldest unpublished outbox event age, job wait time) is a metric with an alert threshold (e.g. > 60 s) documented in the runbook.

## 6. Query-budget tests
A fixture counts SQL statements per request (SQLAlchemy `before_cursor_execute` event). Each endpoint declares a budget (lists ≤ 4, detail ≤ 6, transition ≤ 12 including audit/outbox) and the test fails when exceeded, **and** when the count grows with page size (run with 5 and 50 rows; counts must match).

## 7. Observability (OpenTelemetry)
- Traces: FastAPI, SQLAlchemy, asyncpg, redis, httpx instrumentation; span attributes for tenant (hashed) and route template; context propagated from API to worker through the job payload.
- Metrics: RED per route, DB pool usage, queue lag, cache hit ratio, rate-limit rejections, LLM latency/tokens/fallback rate, breaker state.
- Logs: structlog JSON with `request_id`, `trace_id`, `tenant`, `actor`; secrets and PII filtered by a processor; tested.
- Exporters: OTLP to a collector in Compose (local), console in tests.

## 8. Load-test plan (k6 2.4.0 installed)
Scenarios, each with thresholds that fail the run: `smoke` (1 VU), `baseline` (50 rps, 10 min), `peak` (ramp to 200 rps), `soak` (30 min at 50 rps, watching memory and pool), `spike` (×4 for 60 s), `auth-heavy` (login storm). Data: deterministic generator (50k assets, 100k tickets, 2 tenants for RLS overhead).
Method: warm-up excluded; fixed hardware notes recorded (CPU, RAM, Docker settings); one variable changed at a time; each tuning step stores **before/after** k6 summaries and `EXPLAIN` plans in `docs/evidence/perf/` and a table here:

| Step | Change | Metric | Before | After | Evidence |
|---|---|---|---|---|---|
| — | *to be filled in as features land* | | | | |

Caveat: load generator and server share one laptop, so absolute numbers are indicative and relative before/after comparisons are the valid claim.

## 9. Reliability measures that affect performance
Timeouts on every outbound call (connect 2 s, read 10 s for LLM), retries with jitter only on idempotent calls, circuit breaker around Gemini, health endpoints (`live` = process up, `ready` = DB + Redis + migrations current), graceful shutdown (stop accepting, drain ≤ 30 s, close pools).
