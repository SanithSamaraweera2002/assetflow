# ADR-0001: Modular monolith over microservices

**Status:** Accepted

## Context
Scale target is 50 req/s sustained, 50k assets, 200k tickets (00-requirements §4). One developer, one deployable is feasible; several services is not proportionate. Service boundaries are still enforced in code (import-linter contracts) so the system can be split later if needed.

## Options
1. **Microservices** (identity, assets, tickets, triage, reporting). Independent scaling and deploys.
2. **Classic layered monolith** (shared models, any module imports any other).
3. **Modular monolith** with enforced boundaries, one deployable, one database, separate API/worker processes.

## Decision
Option 3. Modules (`identity`, `assets`, `tickets`, `sla`, `triage`, `reporting`, `audit`) each own their tables, expose only `api.py`, and talk to others via that interface or outbox events. Boundaries are verified by `import-linter` contracts that fail CI.

## Consequences
- ACID transactions across a state change, its history, outbox event and audit row (impossible without sagas in option 1).
- One deploy, one trace, one set of migrations; local dev is `docker compose up`.
- API and worker run from one image with different commands, so the first scaling step (more workers) needs no code change.
- Extraction path is described in 01-architecture-overview §8.

## Trade-offs
- No independent scaling or fault isolation: a memory leak in triage affects the API process if run in-process. Mitigated by running triage only in the worker process.
- Boundary discipline relies on tooling, not network walls. The fitness tests are the compensating control.
- Shared database means a bad migration affects everything.

## Rejected
Microservices: operational cost (service discovery, distributed tracing, sagas, contract versioning) buys nothing at this scale. Layered monolith: boundaries erode, extraction becomes a rewrite.
