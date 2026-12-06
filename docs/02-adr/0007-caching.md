# ADR-0007: Redis cache-aside, ETags, stampede protection, rate limiting

**Status:** Accepted

## Context
Hot paths are report endpoints and read-heavy detail/list views (90% reads). Redis is also required for the sliding-window rate limiter. Postgres is the source of truth.

## Options
Write-through, cache-aside, or HTTP-level caching only. Cache invalidation strategy: TTL only, explicit invalidation, or version-stamped keys.

## Decision
- **Cache-aside** for: report summaries, reference data (categories, calendars), user→permission lookups. Entity detail uses **HTTP ETag** derived from the row `version` (ADR-0015), so `If-None-Match` returns `304` without a Redis call and without serialising the body.
- **Keys** are namespaced `af:{tenant}:{module}:{name}:{params-hash}:v{schema_version}`; tenant is always in the key.
- **Invalidation (explicit):** the outbox consumer for events such as `TicketTransitioned` deletes or bumps a per-tenant, per-report version key. Short TTLs (60–300 s) bound staleness if an invalidation is lost. The rules per cached item are tabled in 07-performance-plan.
- **Stampede protection:** per-key single-flight lock (`SET NX PX`) so one worker recomputes while others serve stale-while-revalidate; plus probabilistic early refresh (XFetch) with jitter on TTL.
- **Rate limiter:** atomic Lua script implementing a sliding-window counter (two buckets, weighted), keyed per user and per IP, returns `remaining` and `retry_after`; response `429` with `Retry-After` and RFC 9457 body. Fails open or closed by route class: auth routes fail **closed**, reads fail **open** (with an alert metric).
- Values are JSON with a schema version; never cache anything containing secrets or other tenants' data under a shared key.

## Implementation status
Only the report cache is built. It uses the version-stamped key approach above with a per-tenant epoch that every successful API write bumps before responding, plus a worker bump when the SLA sweep marks breaches; the TTL is 60 s. Single flight is implemented; stale-while-revalidate and XFetch are not (a waiting request polls for up to one second, then computes itself). Redis errors fall back to the database. Reference-data and permission caches are not built, and the rate limiter is described in ADR-0005. Details and measurements: 07-performance-plan section 11.

## Consequences
Redis outage degrades latency but not correctness (except rate limiting policy above). Cache correctness is testable: tests assert invalidation on each event.

## Trade-offs
Explicit invalidation is more code than TTL-only and is the classic source of bugs; the short TTL backstop and invalidation tests are the compensating controls. Redis 8 licensing (RSALv2/SSPL/AGPLv3 choice) is irrelevant for a self-hosted dev dependency; Valkey is a drop-in alternative.
