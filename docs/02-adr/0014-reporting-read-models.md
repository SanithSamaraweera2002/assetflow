# ADR-0014: CQRS-lite reporting with RLS-safe summary tables

**Status:** Accepted

## Context
Dashboards need heavy aggregates (counts by state, utilisation, volume, SLA breach rate, MTTR, warranty forecast, depreciation). Running them live over 200k tickets on each page view wastes the database and hurts p95.

## Options
1. Live aggregate queries + Redis cache only.
2. PostgreSQL **materialised views**, `REFRESH … CONCURRENTLY`.
3. **Pre-computed summary tables** maintained by a background job (CQRS-lite: separate read models, same database, no separate event store).
4. Separate OLAP store (ClickHouse etc.): overkill.

## Decision
Option 3. **Why not option 2:** materialised views do not support row-level security, so a view over tenant data would let the app role read all tenants and break ADR-0010. Summary tables are ordinary RLS-protected tables.

- Tables: `rpt_asset_state_counts`, `rpt_ticket_daily`, `rpt_sla_daily`, `rpt_assignment_utilisation`, `rpt_warranty_forecast`, `rpt_depreciation_snapshot`, each with `(tenant_id, bucket, …)` keys and `refreshed_at`.
- A refresh job per tenant recomputes from source tables inside one transaction (delete+insert or upsert for affected buckets). Triggered by outbox events (debounced per tenant, e.g. at most once per 30 s) plus a nightly full rebuild as self-healing.
- The reporting module reads **only** its summary tables; write-side modules never import reporting. Report endpoints send `ETag` and `Cache-Control: private, max-age=30`, and are additionally cached in Redis (ADR-0007).
- Depreciation: straight-line, `(cost − salvage) / useful_life_months` per month elapsed, floored at salvage; computed in SQL with the formula covered by property tests against a Python reference.
- MTTR = mean(`resolved_at − created_at`) in **business seconds** from SLA clocks for consistency with SLA reporting; wall-clock MTTR also exposed.

## Implementation status
The reports are first shipped as option 1 without the Redis layer: live aggregates run inside the tenant's row-level-security transaction against indexed source tables, and responses carry a content-hash `ETag` (`If-None-Match` returns 304) and `Cache-Control: private, max-age=30`. The summary tables and the refresh job above are the planned step once measurements on large data sets show the live queries missing the latency budget; the endpoints and response shapes do not change when that happens. Depreciation and months-elapsed are implemented once in SQL and once in Python, and a test compares them. Business-hours MTTR is derived from stopped resolution clocks (target minus remaining), so it excludes time spent in `waiting`; wall-clock MTTR is returned beside it.

## Consequences
Dashboard reads are single-index lookups (target p95 < 100 ms). Data can be up to ~30 s stale; the UI shows `refreshed_at`.

## Trade-offs
More tables and refresh code than live queries; correctness is protected by a test that compares each summary table to the equivalent live query on randomised data.
