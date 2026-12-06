# ADR-0011: Hash-chained, append-only audit log

**Status:** Accepted

## Context
Auditors need evidence that history was not edited or deleted. A normal log table can be altered by anyone with write access, including a compromised application.

## Options
1. Plain append table + app discipline.
2. Append-only via privileges + triggers (no UPDATE/DELETE).
3. **Option 2 + hash chain** (each row commits to the previous row's hash).
4. Blockchain / external ledger (e.g. QLDB-like, public chain).
5. Periodic export to WORM storage only.

## Decision
Option 3, with an external anchor as the optional extra.

**Table** `audit_log(tenant_id, seq, id, occurred_at, actor_id, action, resource_type, resource_id, details jsonb, prev_hash bytea, row_hash bytea)`, `PRIMARY KEY (tenant_id, seq)`.
- `row_hash = SHA-256( prev_hash ‖ canonical(tenant_id, seq, occurred_at, actor_id, action, resource_type, resource_id, details) )`.
- A **BEFORE INSERT trigger** assigns `seq`, fetches the previous row's hash under `pg_advisory_xact_lock(hashtext(tenant))`, and computes `row_hash` with PostgreSQL's `sha256()`. The application cannot choose the hash or sequence number. Genesis row hash is a fixed constant per tenant.
- App role `assetflow_app` has `INSERT` (and `SELECT` via a view limited to read paths) only; **no UPDATE/DELETE/TRUNCATE**. Triggers additionally `RAISE EXCEPTION` on UPDATE, DELETE and TRUNCATE for any role except a documented break-glass owner role used for retention (which itself writes an audit row).
- **Verification:** `GET /api/v1/audit/verify?from=&to=` (auditor/admin) streams rows in `seq` order and recompute hashes **independently in Python** (a second implementation, so a bug in one canonicalisation is detected), reporting the first broken `seq`.
- **Anchoring:** the head `(seq, row_hash)` of each tenant is exported by `python -m assetflow.cli audit-anchor [--out file]` (JSON lines), and the worker logs the same values daily as `audit_anchor` events so they reach the log store, which is outside the database. `audit-check <file>` later confirms that every saved anchor is still present with the same hash and that the chain verifies up to it. Without an external anchor, a database owner could rewrite the *entire* chain consistently (a test does exactly that: the forged chain passes `verify`, and only the anchor catches it). Where the anchors are kept (an append-only file, object-lock bucket, signed tag, separate log system) is the operator's choice; the product does not store them for you, and an attacker who can also rewrite the log store defeats it.

## Why not blockchain
Threat model is "someone with database or application access edits history", with one trusted operator organisation. A hash chain plus external anchor gives tamper-*evidence* at near-zero cost. Distributed consensus solves mutually distrusting parties, which we don't have; it adds latency, cost and operational burden without a stronger guarantee for this threat.

## Cost
Appends within a tenant serialise on the advisory lock (~tens of µs held); measured in the load test, and per-tenant chains avoid global contention. Storage: ~150–300 bytes per row. Verification is O(n) streaming; 2 M rows verify in the order of tens of seconds (to be measured).

## Trade-offs / residual risk
Tamper-*evident*, not tamper-proof: a superuser can still destroy data (detected, not prevented) unless backups/anchors exist. `jsonb::text` canonicalisation depends on PostgreSQL's output format; the canonical form is pinned by a golden-vector test and a migration guard if the PG major version changes.
