# ADR-0010: Multi-tenancy with PostgreSQL Row-Level Security

**Status:** Accepted (assumes multi-tenant default was accepted; if single-tenant is chosen this ADR moves to the cut list and `tenant_id` is dropped)

## Context
Cross-tenant data exposure is the highest-impact bug class for a multi-tenant system. We want isolation that holds even if application code forgets a `WHERE tenant_id = …`.

## Options
1. Database per tenant: strongest isolation, costly operations and migrations.
2. Schema per tenant: migration fan-out, connection-pool complexity.
3. Shared tables with `tenant_id` filtered in application code only: one missed filter leaks data.
4. **Shared tables + `tenant_id` + RLS** enforced by the database.

## Decision
Option 4.
- Every tenant-owned table has `tenant_id uuid not null` and an index starting with it.
- `ALTER TABLE … ENABLE ROW LEVEL SECURITY` **and `FORCE ROW LEVEL SECURITY`**; policy: `USING (tenant_id = current_setting('app.tenant_id')::uuid) WITH CHECK (same)`. If the setting is unset, `current_setting(..., true)` yields NULL → zero rows (fail closed).
- Each request transaction runs `SELECT set_config('app.tenant_id', :tid, true)` (transaction-local, so pooled connections never leak a tenant; `SET LOCAL` equivalent with a bind parameter).
- Runtime role `assetflow_app` is **not the table owner, not superuser, no `BYPASSRLS`**. Migrations run as `assetflow_owner`. A boot check refuses to start if the app role has `rolsuper` or `rolbypassrls`.
- Unique constraints include `tenant_id`. Foreign keys between tenant tables are composite `(tenant_id, id)` so a row cannot reference another tenant's row.
- Redis keys and cache entries embed the tenant (ADR-0007).
- **Materialised views are not used for tenant data** because they do not support RLS and would bypass it; reporting uses RLS-protected summary tables (ADR-0014).

**Proof by test:** with two tenants seeded, the test (a) runs raw SQL as `assetflow_app` with tenant A set and asserts zero tenant-B rows on every table, (b) attempts `INSERT`/`UPDATE` with tenant B's id and asserts a policy violation, (c) runs with no tenant set and asserts zero rows, (d) deliberately uses a repository method that omits the tenant filter and asserts it still returns only tenant A. A meta-test iterates `information_schema` and fails if any table with a `tenant_id` column lacks RLS enabled+forced.

## Consequences
Isolation holds against app bugs. Cost: small planner overhead from the policy predicate, measured in the load test; every migration adding a table must include RLS (checked by the meta-test).

## Trade-offs
Not a defence against a compromised DB superuser or SQL injection running as the app role *with the right tenant set*; parameterised queries and least privilege address that. Noisy-neighbour and per-tenant backup/restore are weaker than DB-per-tenant (documented).
