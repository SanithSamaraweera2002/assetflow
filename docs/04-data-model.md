# 04 — Data Model

PostgreSQL 18.7. All tenant tables carry `tenant_id` and RLS (ADR-0010). PKs are `uuid DEFAULT uuidv7()` (verified on the 18.7 image). Timestamps are `timestamptz` in UTC. Money is `numeric(12,2)` with an ISO currency code. Every mutable aggregate has `version int` (ADR-0015) and `created_at/updated_at`.

## 1. ERD

```mermaid
erDiagram
    tenants ||--o{ users : has
    tenants ||--o{ teams : has
    teams ||--o{ team_members : has
    users ||--o{ team_members : joins
    users ||--o{ refresh_tokens : owns
    tenants ||--o{ assets : owns
    assets ||--o{ asset_state_history : records
    assets ||--o{ assignments : "assigned via"
    users ||--o{ assignments : receives
    assets ||--o{ maintenance_records : has
    users ||--o{ tickets : requests
    teams ||--o{ tickets : "routed to"
    tickets ||--o{ ticket_events : records
    tickets ||--o{ comments : has
    tickets ||--o{ attachments_meta : has
    tickets ||--o{ sla_clocks : times
    tickets ||--o{ triage_suggestions : receives
    assets }o--o{ tickets : "linked (ticket_assets)"
    business_calendars ||--o{ holidays : has
    tenants ||--o{ audit_log : chain
    tenants ||--o{ outbox_events : emits
```

Core table sketches (columns that matter; types abbreviated):

| Table | Key columns | Notes |
|---|---|---|
| `tenants` | id, name, slug, calendar_id | |
| `users` | id, tenant_id, email (citext), password_hash, role (enum), is_active, token_version, version | unique `(tenant_id, email)` |
| `teams`, `team_members` | team_id, user_id, tenant_id | composite FKs `(tenant_id, id)` |
| `refresh_tokens` | id, tenant_id, user_id, family_id, parent_id, token_hash (bytea), expires_at, used_at, revoked_at | stores SHA-256 only |
| `assets` | id, tenant_id, type (enum laptop/license/peripheral), tag (unique per tenant), name, serial, state (enum), purchase_date, purchase_cost, salvage_value, useful_life_months, warranty_end, license_seats, version | `state` guarded by trigger |
| `asset_allowed_transitions` | from_state, to_state | seeded; global reference table |
| `asset_state_history` | id, tenant_id, asset_id, from_state, to_state, actor_id, reason, occurred_at | composite FK to allowed table |
| `assignments` | id, tenant_id, asset_id, user_id, assigned_at, returned_at, assigned_by | partial unique: one open per asset (seat-count rule for licenses) |
| `maintenance_records` | id, tenant_id, asset_id, kind, opened_at, closed_at, cost, notes | open record ⇔ asset `in_repair` |
| `tickets` | id, tenant_id, number, requester_id, assignee_id, team_id, title, description, category, priority, state, created_at, resolved_at, closed_at, version | `number` unique per tenant |
| `ticket_events` | id, ticket_id, from_state, to_state, actor_id, reason, occurred_at | same pattern as asset history |
| `comments` | id, ticket_id, author_id, body, visibility (public/internal), created_at | body length-capped |
| `attachments_meta` | id, ticket_id, filename (sanitised), content_type (allow-list), size_bytes, sha256, storage_key | **metadata only**; no blob |
| `business_calendars`, `holidays`, `sla_policies`, `sla_clocks` | see ADR-0013 | |
| `triage_suggestions` | id, ticket_id, provider, model, category, priority, assignee_id, confidence, status, tokens_in/out, latency_ms, rationale | status enum |
| `audit_log` | tenant_id, seq, id, occurred_at, actor_id, action, resource_*, details, prev_hash, row_hash | ADR-0011 |
| `outbox_events`, `processed_events`, `idempotency_keys` (dead letters are failed Procrastinate jobs) | see ADR-0008, ADR-0015 | |
| `rpt_*` | summary tables | ADR-0014 |

## 2. State machines

**Asset** (`asset_allowed_transitions`):

```mermaid
stateDiagram-v2
    [*] --> procured
    procured --> in_stock: receive
    in_stock --> assigned: assign
    assigned --> in_stock: return
    in_stock --> in_repair: send_to_repair
    assigned --> in_repair: send_to_repair
    in_repair --> in_stock: repaired
    in_stock --> retired: retire
    in_repair --> retired: retire
    procured --> retired: write_off
    retired --> disposed: dispose
    disposed --> [*]
```

Guards: `assign` requires a free seat (licenses) or no open assignment (hardware) and an active assignee; `send_to_repair` from `assigned` closes the open assignment in the same transaction; `retire` requires no open assignment and no open maintenance; `dispose` is final (no outgoing rows).

**Ticket:**

```mermaid
stateDiagram-v2
    [*] --> new
    new --> triaged: triage
    triaged --> in_progress: start
    in_progress --> waiting: wait_for_requester
    waiting --> in_progress: requester_replied
    in_progress --> resolved: resolve
    resolved --> in_progress: reopen
    resolved --> closed: close
    new --> closed: cancel
    triaged --> closed: cancel
```

Side effects (SLA clock pause/resume, `resolved_at`) are triggered by transitions inside the same transaction; a `resolved` ticket auto-closes after N days via a scheduled job.

## 3. Constraints that carry business rules
- Native enum types for `state`, `type`, `role`, `priority`.
- `CHECK (purchase_cost >= 0 AND salvage_value BETWEEN 0 AND purchase_cost AND useful_life_months > 0)`.
- `CHECK ((state = 'disposed') = (disposed_at IS NOT NULL))`.
- Partial unique index `assignments (asset_id) WHERE returned_at IS NULL` (hardware); license seat limit by a constraint trigger counting open assignments ≤ `license_seats`.
- `CHECK (returned_at IS NULL OR returned_at >= assigned_at)`.
- Composite FKs `(tenant_id, x_id) → x(tenant_id, id)` everywhere, so cross-tenant references are structurally impossible.
- `comments.body` ≤ 10,000 chars; `title` ≤ 200; attachment `size_bytes ≤ limit`, `content_type` from an allow-list enum.

## 4. Indexes and the query each serves

Each index below is justified by saved `EXPLAIN (ANALYZE, BUFFERS)` output in `docs/evidence/explain/` once data exists.

| Index | Query served | Type notes |
|---|---|---|
| `assets (tenant_id, state, id)` | Asset list filtered by state, keyset by id | Covers default list; `INCLUDE (name, tag)` for index-only scan |
| `assets (tenant_id, lower(tag))` unique | Lookup/search by asset tag | |
| `assets (tenant_id, warranty_end) WHERE state NOT IN ('retired','disposed')` | Warranty-expiry forecast | **Partial**: excludes dead assets, smaller and hotter |
| `assignments (tenant_id, user_id, assigned_at DESC)` | "My assets", user detail | |
| `assignments (asset_id) WHERE returned_at IS NULL` unique | Current holder + invariant | **Partial unique** |
| `asset_state_history (asset_id, occurred_at DESC)` | Asset timeline | |
| `tickets (tenant_id, state, created_at DESC, id DESC)` | Ticket queue by state, newest first, keyset | Main list index |
| `tickets (tenant_id, assignee_id, state) WHERE state IN ('triaged','in_progress','waiting')` | Technician "my open work" | **Partial** on active states |
| `tickets (tenant_id, requester_id, created_at DESC, id DESC)` | Requester's own tickets (ABAC scope) | |
| `tickets (tenant_id, number)` unique | Search by ticket number | |
| `sla_clocks (due_at) WHERE state = 'running' AND breached_at IS NULL` | Minute breach sweep | **Partial**; tiny and scanned every minute |
| `outbox_events (created_at) WHERE published_at IS NULL` | Relay polling with SKIP LOCKED | **Partial**, stays small |
| `refresh_tokens (token_hash)` unique; `(family_id)` | Token lookup; family revoke | |
| `audit_log (tenant_id, seq)` PK; `(tenant_id, resource_type, resource_id, seq DESC)` | Chain walk; per-resource history | |
| `idempotency_keys (tenant_id, actor_id, key)` unique | Replay detection | |
| `comments (ticket_id, created_at, id)` | Ticket thread keyset | |
| GIN `tickets USING gin (to_tsvector('simple', title \|\| ' ' \|\| description))` | Full-text search (stretch) | Optional; weighed against write cost |

Deliberately **not** indexed: low-selectivity columns alone (e.g. `type`), and every column in the sort whitelist beyond the ones above; adding an index requires a query and an `EXPLAIN` that justifies it.

## 5. Roles and privileges
- `assetflow_owner`: owns schema, runs Alembic. Not used at runtime.
- `assetflow_app`: `SELECT/INSERT/UPDATE/DELETE` on business tables (no DELETE on history tables), **`INSERT` only on `audit_log`** (+ `SELECT` for verify through the owner-defined view), no DDL, `NOBYPASSRLS`, not superuser.
- `assetflow_readonly` (reporting/ops): `SELECT` on `rpt_*` only.
- Boot check verifies these properties and refuses to start otherwise.

## 6. Migration strategy
- **Alembic**, async env, one linear history, migration files named by sequence + slug; autogenerate is a starting point and is always reviewed by hand (triggers, RLS, enums and partial indexes are not reliably autogenerated).
- **Expand → migrate → contract:** additive change first (nullable column, new table), backfill in batches, switch code, drop later. No destructive change in the same release as the code that stops using it.
- Large index builds use `CREATE INDEX CONCURRENTLY` (migration marked non-transactional); `lock_timeout` and `statement_timeout` set per migration to avoid blocking production.
- **Tests:** (1) upgrade head on an empty DB; (2) downgrade to base and back (every migration has a working `downgrade`, or is explicitly marked irreversible with a reason); (3) schema after `upgrade head` equals models metadata (no drift, `alembic check`); (4) meta-tests for RLS enabled+forced on every tenant table, and for privileges of `assetflow_app`; (5) data-migration test with seeded old-shape rows.
- CI job "migration check" runs these against a Postgres 18 Testcontainer; a second job upgrades from the previous release tag's schema.
