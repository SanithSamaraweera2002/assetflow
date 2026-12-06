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
| Report summaries (**implemented**) | `af:{t}:rpt:{epoch}:{name}:{params-hash}:v1` | 60 s | Per-tenant epoch bump on every successful API write and on worker SLA breaches | Redis `SET NX PX` single flight; no XFetch |
| Reference data (categories, calendars, policies) | `af:{t}:ref:{name}` | 300 s | admin update event | single-flight |
| Permission lookups | `af:{t}:perm:{user}` | 60 s | role/team change event | — |
| Entity reads | HTTP `ETag`/`304` | n/a | version bump | n/a |

Report cache outcomes (`hit`, `wait_hit`, `miss`, `error`, `bypass`, `bump_error`) are exported as `af_report_cache_total`. Only the report row of this table exists; reference-data and permission caches are not built. Tests cover invalidation by write, tenant isolation, single flight and Redis failure (see section 11).

## 5. Background work
LLM triage, report refresh, notifications and SLA sweeps run in the worker (ADR-0008). Retries: exponential backoff, full jitter, capped attempts, then the job stays failed (the dead letter). Queue lag (oldest unpublished outbox event age, job wait time) is a metric with an alert threshold (e.g. > 60 s) documented in the runbook.

## 6. Query-budget tests
A fixture counts SQL statements per request (SQLAlchemy `before_cursor_execute` event). Each endpoint declares a budget (lists ≤ 4, detail ≤ 6, transition ≤ 12 including audit/outbox) and the test fails when exceeded, **and** when the count grows with page size (run with 5 and 50 rows; counts must match).

## 7. Observability (OpenTelemetry)
- Traces: FastAPI, SQLAlchemy, asyncpg, redis, httpx instrumentation; span attributes for tenant (hashed) and route template; context propagated from API to worker through the job payload.
- Metrics (implemented with `prometheus-client`, see below): RED per route, DB pool usage, queue lag, worker loop and job counters, triage suggestions by source. Not yet exported: cache hit ratio (there is no cache yet), rate-limit rejections, LLM latency and tokens, breaker state.
- Logs: structlog JSON with `request_id`, `trace_id`, `tenant`, `actor`; secrets and PII filtered by a processor; tested.
- Exporters: OTLP to a collector in Compose (local), console in tests.

## 8. Load-test plan (original plan; the measured runs used `scripts/loadtest.py`, see section 12)
Scenarios, each with thresholds that fail the run: `smoke` (1 VU), `baseline` (50 rps, 10 min), `peak` (ramp to 200 rps), `soak` (30 min at 50 rps, watching memory and pool), `spike` (×4 for 60 s), `auth-heavy` (login storm). Data: deterministic generator (50k assets, 100k tickets, 2 tenants for RLS overhead).
Method: warm-up excluded; fixed hardware notes recorded (CPU, RAM, Docker settings); one variable changed at a time; each tuning step stores **before/after** k6 summaries and `EXPLAIN` plans in `docs/evidence/perf/` and a table here:

| Step | Change | Metric | Before | After | Evidence |
|---|---|---|---|---|---|
| — | *to be filled in as features land* | | | | |

Caveat: load generator and server share one laptop, so absolute numbers are indicative and relative before/after comparisons are the valid claim.

## 9. Reliability measures that affect performance
Timeouts on every outbound call (connect 2 s, read 10 s for LLM), retries with jitter only on idempotent calls, circuit breaker around Gemini, health endpoints (`live` = process up, `ready` = DB + Redis + migrations current), graceful shutdown (stop accepting, drain ≤ 30 s, close pools).

## 9. Measured results (2026-12-06, hardening review)

Method: `scripts/perf_explain.py` creates a throwaway database, loads one tenant with 100,000 tickets (about 60,000 resolved or closed, with 120,000 SLA clocks), 33,000 assets, 215 users, 100,000 audit entries and 50,000 notifications, then calls the real services as the restricted application role (row-level security on) and records wall time per call (15 runs after a warm-up, in process, no HTTP) plus `EXPLAIN (ANALYZE, BUFFERS)` of every SELECT. Hardware: a developer laptop, PostgreSQL 18 in Docker. This measures database and service time only; it is **not** a k6 load test, and no concurrency, network, serialisation or auth cost is included.

| Call | p50 | Plan |
|---|---|---|
| Tickets, first page (50) | 6.9 ms | Backward index scan on `ix_tickets_created`, 0.2 ms in the database |
| Tickets, filtered by state | 6.3 ms | `ix_tickets_state` |
| Assets, first page | 5.1 ms | index scan |
| Audit, latest page | 4.2 ms | primary key scan |
| Notifications, unread page | 8.9 ms | `ix_notifications_user` |
| Report: asset counts by state | 12.0 ms | single aggregate |
| Report: warranty forecast | 33.9 ms | two aggregates |
| Report: depreciation | 46.2 ms | aggregate with the month arithmetic in SQL |
| Report: ticket volume (1 year) | 60.4 ms | bitmap scan of ~100k rows, sort, aggregate |
| Report: time to resolve | 65.0 ms | join of tickets and clocks, aggregate |
| **Report: SLA breach rate** | **169.8 ms** | nested loop over 120,000 clocks, one ticket lookup each (about 836,000 buffer hits) |
| Audit chain verification | 3.2 s | 101 queries of 1,000 rows, hashes recomputed in Python; linear in log size |

What this says:
- Paged lists and detail-style reads are well inside the 100 ms budget (milliseconds), and the query-budget tests already keep the statement count constant as page size grows.
- Four reports take 46 to 170 ms at this size. Only the SLA report is over the 100 ms p95 target for reports (section 1). Its cost is the join from every clock to its ticket for the priority; the reports are live aggregates with `Cache-Control: private, no-cache` and ETag/304 (changed from `max-age=30` once the Redis cache existed, see section 11). This was fixed in migration 0008 (see the next section).
- Audit verification is an operator action, linear in the log; 100,000 entries take about 3 s.
- Not measured: concurrent load, ticket creation under contention (counter row and audit lock), login capacity, memory, connection-pool sizing. Concurrent load was measured afterwards, see section 12. k6 is not installed on this machine and was not used.
- The sections on Redis caching and OpenTelemetry tracing above remain design intent; neither is implemented (see the threat model's implementation table). Metrics are implemented, see the next section.

### Fix: ticket priority stored on the SLA clock (2026-12-06)

Migration 0008 adds `sla_clocks.ticket_priority`, filled by a trigger when a clock is created and kept in step by a trigger when a ticket's priority changes, plus a partial covering index `ix_sla_clocks_report` on `(tenant_id, ticket_priority, target) INCLUDE (breached_at) WHERE state <> 'pending'`. The report now groups the clock table alone: one bitmap scan of 120,000 rows instead of a nested loop with a ticket lookup per clock.

Same method and dataset as above, run again after the change:

| Call | Before | After |
|---|---|---|
| **Report: SLA breach rate** | **169.8 ms** | **21.0 ms** (14 ms of execution in the database, about 2,300 buffer hits against about 836,000) |
| Report: time to resolve | 65.0 ms | 49.2 ms |
| Report: ticket volume (1 year) | 60.4 ms | 80.5 ms |
| Report: asset counts by state | 12.0 ms | 18.0 ms |

Every report is now under the 100 ms p95 target for this single-user, in-process measurement. The small movements in the other rows are run-to-run noise on a laptop (the stack was also running); they did not change plans. Audit chain verification measured 0.6 s in this run against 3.2 s earlier; the cause was not investigated, so treat the earlier figure as the cautious one.

A note on the measuring script: its first run after this change failed with a statement timeout in the time-to-resolve query. The cause was stale planner statistics (the seed data was written after autovacuum last sampled the table, and the script's `ANALYZE` ran as the application role, which cannot analyse tables it does not own), not the migration. The script now runs `ANALYZE` as the owner after seeding, so results no longer depend on autovacuum timing.

## 10. Metrics as implemented (2026-12-06)

| Series | Type | Labels | Meaning |
|---|---|---|---|
| `af_http_requests_total` | counter | method, route, status | Every request; `route` is the matched template (`/api/v1/tickets/{ticket_id}`) or `unmatched` |
| `af_http_request_duration_seconds` | histogram | method, route | Buckets from 5 ms to 5 s, so the SLO percentiles can be read off the p50/p95/p99 queries |
| `af_http_requests_in_flight` | gauge | | Requests being handled now |
| `af_db_pool_connections` | gauge | state (`size`, `checked_out`, `overflow`) | Read from the pool at scrape time |
| `af_outbox_pending_events`, `af_outbox_oldest_pending_age_seconds` | gauge | | Queue lag: read at scrape time through a function that returns only counts and an age across tenants |
| `af_scrape_errors_total` | counter | source | Gauges that could not be read |
| `af_worker_loop_runs_total` | counter | loop, outcome | Outbox relay, SLA sweep, purge and anchor loops (worker, port 9100) |
| `af_outbox_relayed_total`, `af_events_delivered_total`, `af_sla_breaches_marked_total` | counter | | Worker throughput |
| `af_triage_suggestions_total` | counter | source (`rules`, `gemini`, `rules_fallback`) | How suggestions were produced; a rising `rules_fallback` share means the model is failing |

Decisions and limits:
- `/metrics` answers 404 unless `AF_METRICS_TOKEN` is set and 401 without the right bearer token. It is not proxied by the web container and is not in the OpenAPI schema. The worker's endpoint (port 9100) has no authentication and is meant for the container network only; do not publish it.
- Labels never contain a tenant, user, email or id, and a test scrapes after a logged-in request to prove it. The cost is that you cannot break a metric down per tenant.
- One registry per process. With several API processes each exposes its own counters; Prometheus sums them. No multi-process mode is used.
- No alert rules or dashboards are shipped. Reasonable first alerts: `af_outbox_oldest_pending_age_seconds > 60`, a rising `af_worker_loop_runs_total{outcome="error"}`, and p95 of `af_http_request_duration_seconds` above the SLO in section 1.
- Measured cost of the middleware has not been isolated; it is two counter updates and one histogram observation per request.

## 11. Report cache as implemented (2026-12-06)

Design (ADR-0007, report row):
- **Key:** `af:{tenant}:rpt:{epoch}:{name}:{hash of params}:v1`. The tenant is the authenticated caller's, never request input; permissions (`REPORT_READ`, `REPORT_FINANCE`) are checked before the cache is consulted, so a cached depreciation report is not served to a technician.
- **Invalidation:** each tenant has an `epoch`. Any API write that returns below 400 bumps it before the response is sent, so the writer's next read is fresh and every old entry becomes unreachable (it expires by TTL). Rejected writes do not bump. The worker bumps every tenant when the SLA sweep marks breaches, because no API request saw that change.
- **Race safety:** a reader fetches the epoch before querying the database. A slow read that overlaps a write therefore stores its result under the old epoch, where nobody looks. The epoch starts from a nanosecond timestamp, so an evicted epoch key cannot repeat an old number.
- **Single flight:** on a miss one process takes a 5 s lock and computes; others poll for up to 1 s, then compute themselves. A test fires 15 concurrent cold requests and sees one database computation.
- **Failure mode:** every Redis call has a 250 ms timeout. On any Redis error the request is answered from the database and `af_report_cache_total{outcome="error"}` increases. Writes never fail because of the cache.
- **Off switch:** `AF_REPORT_CACHE_TTL_S=0`.

Measured with the same method and 100,000-ticket dataset as section 9, using the real service and a local Redis (127.0.0.1), p50 over 15 runs after a warm-up:

| Report | Database | Cache hit | Queries on a hit |
|---|---|---|---|
| Ticket volume (1 year) | 77.0 ms | 1.7 ms | 0 |
| SLA breach rate | 21.2 ms | 2.1 ms | 0 |

These are service times in one process, without HTTP, authentication or network. They show what the cache removes (the database work), not an end-to-end latency.

Limits worth knowing:
- Staleness for changes made outside the API (a manual database edit, the worker's SLA sweep when Redis is unreachable) is bounded by the 60 s TTL.
- Any write by a tenant discards all of that tenant's cached reports, including writes that cannot change them (a comment). That is deliberate: it is cheap and cannot miss a case.
- Responses carry `Cache-Control: private, no-cache` with an ETag: the browser revalidates on every use and the server answers 304 from Redis in about a millisecond, so a dashboard is never stale in the same tab after an edit. The cost is one small request per view instead of none. (Earlier it was `max-age=30`, which could show a report up to 30 s old.)
- One Redis. With a Redis outage every report read goes to the database, the same cost as before the cache.
- A pitfall found while measuring: on this Windows machine `localhost` resolves to IPv6 first and Redis connections stalled until the timeout, so the cache silently fell back to the database. It failed safe, but a misconfigured host name makes the cache useless without any error to the user; the `error` counter is how you would notice.

## 12. Load test results (2026-12-06)

**Tool.** `scripts/loadtest.py`, a Python (httpx) open-loop generator: requests are scheduled at a fixed rate and latency is measured from the scheduled time, so a slow server shows up as latency instead of a lower request rate. It is not k6. Mix per 100 requests: 75 reads (ticket lists and details, asset lists and details, notifications), 15 reports (5 kinds), 5 ticket creates, 5 comments. Pass/fail uses the SLOs in section 1 and an error rate under 0.1 %.

**Setup (all on one machine, so numbers are indicative).** Intel i7-13650HX laptop, 16 GB RAM, Windows 11. PostgreSQL 18 and Redis 8 in Docker. One uvicorn process (no workers) started outside Docker on 127.0.0.1:8001, the load generator on the same machine. Dataset: the `perf` tenant from `scripts/perf_explain.py --seed-only` (100,000 tickets, 33,000 assets, 216 users). Server settings changed for the run: per-user, login-IP and login-identity rate limits raised to 1,000,000 per minute (otherwise one user at 50 req/s is throttled by design), log level WARNING, metrics token set. Pool as shipped: 10 connections plus 10 overflow, 5 s wait. The worker was not running, so the outbox only grew (peak 2,880 pending); that does not affect request latency.

| Scenario | Rate | Result | read p95/p99 | report p95/p99 | write p95/p99 | Server peaks |
|---|---|---|---|---|---|---|
| smoke | 5 req/s, 30 s | pass, 0 errors | 49 / 57 ms | 85 / 85 ms | 95 / 95 ms | 3 in flight, pool 1 |
| baseline | 50 req/s, 120 s (6,000 requests) | pass, 0 errors | 26 / 29 ms | 71 / 78 ms | 48 / 54 ms | 4 in flight, pool 1 |
| peak ramp | 50, 100, 150, 200 req/s (20 to 30 s each, 14,500 requests, all offered rates achieved) | pass, 0 errors | 41 / 140 ms | 87 / 165 ms | 144 / 320 ms | 34 in flight, pool 20 of 20 |
| login storm | 8 concurrent clients, 33 logins/s, 3,997 logins | pass, 0 errors | login p95 261 ms, p99 276 ms (SLO 500 / 800) | | | |

Reading it: one process handles 200 req/s of this mix within the SLOs, but the peak ramp used every pooled connection (20 of 20) and write p95 is at 144 ms against a 150 ms limit. That is the edge: more load or a slower disk would start queueing on the pool. Raising the pool or adding processes is the next step, and has not been tested.

**A failed run, reported as it happened.** The first 120 s baseline at 50 req/s failed badly: 34 req/s achieved, p50 about 9 s, 12 % errors, the pool exhausted ("QueuePool limit of size 10 overflow 10 reached"), statement and lock timeouts. I could not reproduce it: after repairing the benchmark data and rerunning at 10, 25, 35 and 50 req/s, every run passed with the pool at 1 to 3 connections. What I know: before that run the seed had left the ticket counter behind the existing ticket numbers, so ticket creation hit duplicate-number errors (fixed in the seed, and the counter repaired); and the planner statistics of the freshly loaded database were not yet analysed. My best explanation is that stale statistics made a few queries slow, which held connections and let the pool exhaust, but I did not prove it. I did not change product code for it. Treat it as a reminder that the service has no protection against a pool collapse other than the 5 s wait and the statement timeout, and that load tests must run on analysed data.

**Not done.** No soak (30 min) or spike run. No multi-process or multi-tenant run. No test with the worker running, so contention between the worker's sweep and request traffic is unmeasured. The raw results are in `internal/17-load-*.json` (not committed).
