# ADR-0004: Keyset pagination with signed cursors

**Status:** Accepted

## Context
Lists (assets 50k, tickets 200k, audit 2M) are browsed, filtered and sorted. Deep `OFFSET` scans cost O(offset) and give unstable pages when rows are inserted.

## Options
1. `LIMIT/OFFSET`: simple, supports "jump to page N", slow and unstable at depth.
2. **Keyset** (`WHERE (sort_col, id) > (:v, :id) ORDER BY sort_col, id LIMIT n+1`): constant cost with a matching index, stable.
3. Cursor tokens stored server-side: stateful, needs expiry.

## Decision
Keyset on `(sort_key, id)`, where `id` (UUIDv7) is the tiebreaker. The cursor is an **opaque base64url string containing the last sort value, id, sort/filter fingerprint, and an HMAC** (key from settings). Tampering, or reusing a cursor with different filters or sort, returns `400` problem. Sorting is limited to a **whitelist** per resource, each backed by an index (04-data-model). `limit` default 50, max 200. Response: `{ "items": [...], "next_cursor": "..." | null }`; no total count by default (`?include_total=true` runs a separately budgeted, cached `count`).

## Consequences
- Predictable latency at any depth, verified by `EXPLAIN (ANALYZE, BUFFERS)` stored in docs.
- Clients cannot jump to arbitrary pages; UI uses next/previous and infinite scroll.
- Signing prevents the cursor from becoming an injection vector or a way to probe data.

## Trade-offs
Nullable sort columns need `NULLS LAST` handling and a three-part comparison; whitelisting only non-null sortable columns avoids this. Descending sorts need a matching descending index or backward index scan, called out per index.
