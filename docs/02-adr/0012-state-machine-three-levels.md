# ADR-0012: State machines enforced in domain, API and database

**Status:** Accepted

## Context
Assets and tickets have lifecycles. "Illegal states unrepresentable" means a bug in any one layer cannot corrupt state.

## Decision
Two machines: **Asset** `procured → in_stock ⇄ assigned`, `in_stock|assigned → in_repair → in_stock`, `* → retired → disposed` (final), and **Ticket** `new → triaged → in_progress ⇄ waiting → resolved → closed`, plus `resolved → in_progress` (reopen). The exact transition tables, guards and side effects are in 04-data-model §state machines.

| Level | Mechanism | Catches |
|---|---|---|
| **Domain** | Pure Python: `Enum` states + a single `TRANSITIONS: dict[State, frozenset[State]]` and guard functions; aggregate method `transition(to, actor, reason)` raises `IllegalTransition` | Business logic bugs; fast unit and property tests |
| **API** | State changes only via `POST /assets/{id}/transitions` (a command with a named target and reason), never by PATCHing `state`; `If-Match` + idempotency key; illegal → `409` problem with allowed transitions listed | Client misuse; races (version check) |
| **Database** | Lookup table `asset_allowed_transitions(from_state, to_state)` seeded by migration; **BEFORE UPDATE OF state trigger** rejects pairs not in the table; native enum types; `asset_state_history` has a composite FK `(from_state, to_state)` → allowed table; CHECK constraints for invariants (e.g. `state = 'disposed'` ⇒ `disposed_at IS NOT NULL`; `state = 'assigned'` ⇔ exactly one open assignment, enforced by a partial unique index on `assignments(asset_id) WHERE returned_at IS NULL` plus a deferred constraint trigger) | Direct SQL, buggy services, migrations |

A **consistency test** asserts that the Python table and the seeded DB table are identical, so the layers cannot drift.

**Property-based test (Hypothesis `RuleBasedStateMachine`):** random sequences of commands run against the real DB through the service; invariants after every step: state ∈ allowed set; history is a valid path through the machine; at most one open assignment; `state=assigned` iff an open assignment exists; and *any* direct `UPDATE assets SET state = <random>` either follows an allowed pair or raises. This is the key correctness test for the lifecycle.

## Consequences
Three places encode the rules, which is deliberate redundancy; the drift test makes the cost manageable.

## Trade-offs
Triggers are less visible than application code and need migration tests; accepted because the database is the last line of defence. Adding a state means one migration + one table edit + tests.
