# ADR-0006: RBAC + ABAC in one policy layer

**Status:** Accepted

## Context
Roles: admin, technician, requester, auditor. Rules also depend on attributes: a requester sees only their own tickets and assets; a technician acts on tickets in their teams; an auditor is read-only but can read the audit log.

## Options
1. Scattered `if user.role == ...` in handlers: unreviewable, drifts.
2. Decorator-only RBAC: cannot express ownership.
3. External engine (OPA, Cedar, Casbin): powerful, extra moving part and language.
4. **In-process policy module**: pure functions `can(actor, action, resource) -> Decision`, plus query-scoping `scope(actor, action) -> SQL filter`.

## Decision
Option 4. One module `platform/policy` defines an `Action` enum (e.g. `ticket:transition`, `asset:assign`, `audit:read`) and a declarative rule table `(action → role predicates + attribute predicates)`. Every route declares its required `Action` through one dependency; a route without a declaration fails a startup check and a test. For lists, the same rules produce a SQL predicate so unauthorised rows are never fetched (defence against list-based BOLA), and RLS provides the tenant floor beneath it (ADR-0010). Denials return 403 (or 404 when revealing existence is itself a leak, e.g. another requester's ticket), and are audit-logged.

**Authorisation matrix test:** generated from the OpenAPI spec at test time. For each `(operation, role)` the test calls the endpoint with a token of that role and asserts allowed/denied against the expected matrix stored in `policy/matrix.yaml`. A new endpoint without a matrix entry fails CI.

## Consequences
- Rules are reviewable in one file; behaviour is covered by a table-driven test.
- Policy is code, so it deploys with the app and is versioned.

## Trade-offs
No runtime-editable policies (an admin UI for rules is out of scope). Query scoping and `can()` must stay consistent; a property test asserts that for random rows `can()` agrees with the scoped query.
