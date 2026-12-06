# 00 — Requirements (AssetFlow)

Date: 2026-12-06

## 1. Purpose

AssetFlow is an IT Asset and Service Request Management System. Each design choice is recorded as an ADR so it can be traced and challenged.

## 2. Verified environment facts (2026-12-06)

| Item | Finding |
|---|---|
| OS | Windows 11 Pro 10.0.26300, 15.7 GB RAM, 892 GB free on D: |
| Python | System 3.11.3 only. `uv 0.11.29` present; can fetch **3.14.6** and **3.13.14** (verified with `uv python list`) |
| Node / npm | 22.23.1 / 10.9.8 |
| Git | 2.55.0 (no `gh` CLI) |
| Docker | CLI 29.8.2, Compose v5.6.0 installed, but **daemon not running** (engine pipe missing) |
| PostgreSQL | 16.14 client; a `postgres` process already listens on **5432** |
| Redis | A `redis-server` process already listens on **6379** (not installed on PATH) |
| Missing | `gh`, `pnpm`, `k6`, `trivy`, `redis-cli` |

Latest stable on PyPI/npm, checked today: FastAPI 0.165.2, SQLAlchemy 2.1.10, Alembic 1.20.1, Pydantic 2.14.4, asyncpg 0.32.0, redis-py 8.2.0, uvicorn 0.55.0, PyJWT 2.15.1, argon2-cffi 25.1.0, OpenTelemetry SDK 1.46.1, schemathesis 4.35.0, hypothesis 6.170.29, pytest 9.2.0, testcontainers 4.15.0, ruff 0.17.6, mypy 2.4.1, import-linter 2.17, React 19.3.1, Vite 8.4.1, TypeScript 7.0.2, TanStack Query 5.108.5, Zod 4.6.7, Vitest 5.1.2, Playwright 1.65.2, ESLint 10.16.0.

Verified before pinning: SQLAlchemy 2.1 breaking changes versus 2.0, TypeScript 7 toolchain compatibility (typescript-eslint, Vite), Python 3.14 wheel availability for asyncpg/argon2-cffi/pydantic-core. Fallback is Python 3.13.

## 3. Functional requirements

**FR-1 Identity & access.** Register/login, logout, refresh. Roles: admin, technician, requester, auditor. Ownership rules (a requester sees only their own tickets and assets).
**FR-2 Users & teams.** CRUD, team membership, deactivation (soft).
**FR-3 Assets.** Types: laptop, license, peripheral. Attributes: serial/licence key reference, purchase date and cost, warranty end, depreciation parameters. Lifecycle FSM: `procured → in_stock → assigned → in_repair → retired → disposed` with explicit allowed transitions. Every transition is recorded with actor, time and reason.
**FR-4 Assignment history.** Assign, return, reassign; full history; at most one open assignment per asset (DB-enforced).
**FR-5 Maintenance records.** Open/close repair or maintenance entries, linked to asset state transitions.
**FR-6 Service requests.** Workflow `new → triaged → in_progress → waiting → resolved → closed` (reopen allowed from `resolved`). Comments; attachment metadata only (no binary storage in v1).
**FR-7 SLA engine.** Per-priority response/resolution targets counted in business hours, with holidays, pausing while `waiting`. Breach detection.
**FR-8 Reporting.** Asset counts by state, assignment utilisation, ticket volume, SLA breach rate, MTTR, warranty expiry forecast, straight-line depreciation summary. Served from materialised views/pre-computed tables refreshed in the background.
**FR-9 LLM triage.** For new requests: propose priority, category, suggested assignee through function calling with strict JSON-schema output. Low confidence → human queue. Rules-based fallback when the model is unavailable.
**FR-10 Audit log.** Append-only, hash-chained, with a verification command and endpoint.
**FR-11 Notifications.** In-app only in v1, produced via the outbox.
**FR-12 Dashboard.** React SPA: login, asset list/detail, ticket list/detail, reports.

## 4. Non-functional requirements (stated as numbers)

### Scale assumptions
- Tenant size: 5,000 users, 50,000 assets, 200,000 tickets (cumulative), 2 M audit entries.
- Load: 50 req/s sustained, 200 req/s peak on a single instance; read:write ≈ 90:10.
- Seed data for load tests: 50,000 assets, 100,000 tickets (generated, deterministic seed).

### Latency SLOs (single API instance, local Postgres, k6 on same host)
| Endpoint class | p50 | p95 | p99 |
|---|---|---|---|
| Authenticated reads (list, detail) | 25 ms | 100 ms | 250 ms |
| Writes (create, transition) | 40 ms | 150 ms | 400 ms |
| Reports (cached/materialised) | 20 ms | 100 ms | 250 ms |
| Login (Argon2id, intentionally costly) | — | 500 ms | 800 ms |

Triage runs off the request path; end-to-end target: ticket creation returns in < 150 ms p95, triage suggestion appears < 30 s p95 (LLM-bound, not an API SLO).
These numbers are **hypotheses**; they are confirmed or revised with k6 evidence in `07-performance-plan.md`.

### Availability and reliability
- Target 99.5% monthly for the API (single region, a single instance is acceptable; the high-availability path is documented).
- RPO ≤ 5 min (WAL archiving documented, not implemented locally); RTO ≤ 30 min (documented runbook).
- Graceful shutdown drains in-flight requests within 30 s. No lost events: outbox + at-least-once + idempotent consumers.

### Security
- OWASP ASVS L2 as the target profile (selected controls from L3 for the audit log). Evidence per control in `06-security-threat-model.md`.
- Argon2id parameters tuned to ~100–250 ms per hash on the dev machine and recorded.
- Access token 10 min; refresh token 7 days sliding, rotating, reuse → family revoked.
- No secrets in repo or logs; boot fails fast on missing/invalid configuration.
- Zero known high/critical vulnerabilities in dependencies and image at release time.

### Quality gates
- Backend line coverage ≥ 85% overall; ≥ 95% on domain, auth and policy modules. Mutation testing is out of scope for v1 (stretch).
- `ruff`, `mypy --strict`, `import-linter` contracts: zero violations.
- Query budgets: list endpoints ≤ 4 queries, detail ≤ 6, regardless of page size.

### Maintainability
- Modular monolith with import-linter enforced boundaries; any module extractable by replacing its in-process interface with a network client.

## 5. Out of scope (v1)
- Binary file storage (attachments are metadata only).
- Email/SMS/Slack delivery; SSO/SAML/OIDC federation (design noted in ADR); MFA (listed as a residual risk).
- Barcode/QR scanning, agent-based discovery, procurement/purchase orders, financial accounting.
- Multi-region deployment, Kubernetes manifests, autoscaling.
- Fine-tuning or hosting models; RAG over a knowledge base.
- Mobile app; i18n beyond English.

## 6. Risks

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | Scope is very large for one developer | High | High | Vertical slices; "edge" features prioritised; each slice is demo-able; cut list pre-agreed (see §7) |
| R2 | Bleeding-edge versions (Python 3.14, TS 7, SQLAlchemy 2.1) break tooling | Medium | Medium | Verified in an early spike; fallback to 3.13 / TS 5.x recorded in an ADR |
| R3 | Docker daemon not running; ports 5432/6379 already taken by local services | High | Low | Compose uses alternate host ports (e.g. 55432/56379); Testcontainers uses random ports |
| R4 | LLM cost or key leakage | Medium | Medium | Hard budget cap, key in `.env` only (git-ignored), mock provider as default in CI, eval harness replays recorded responses |
| R5 | Prompt injection via ticket text | High | Medium | Untrusted-data framing, schema-constrained output, deterministic validator before any write, guardrail tests |
| R6 | RLS bypass via superuser/owner connection | Medium | High | App connects as non-owner role without `BYPASSRLS`; test proves cross-tenant read returns zero rows |
| R7 | SLA algorithm edge cases (DST, holidays, timezones) | High | Medium | Property-based tests; all arithmetic in UTC with per-calendar timezone; documented algorithm |
| R8 | Hash-chain write contention (serialised appends) | Medium | Medium | Single advisory lock per chain; measured; batching documented as scale path |
| R9 | Windows-specific tooling friction (paths, Testcontainers on Docker Desktop) | Medium | Low | CI on Linux is the source of truth; WSL2 available |
| R10 | Third-party package maintenance (e.g. `arq` is in maintenance mode) | Medium | Low | Queue sits behind a port; ADR compares arq, Procrastinate (Postgres-backed), Celery |

## 7. Pre-agreed cut list (if time runs short, drop in this order)
1. Playwright e2e beyond the 2 critical flows
2. Depreciation report
3. Multi-tenancy RLS
4. Cloud deploy job (CI still builds and scans the image)

## 8. Open decisions
Decisions are recorded as ADRs in [02-adr](02-adr/README.md).
