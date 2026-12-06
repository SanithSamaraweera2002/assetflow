# 08 — Testing Strategy

Rule: no SQLite stand-ins. Integration tests run against real PostgreSQL 18 and Redis 8 in Testcontainers (Docker confirmed running; 29.8.2).

## 1. Pyramid

| Layer | Share | Scope | Tools |
|---|---|---|---|
| **Unit** | ~60% | Domain (state machines, SLA arithmetic, policy rules, hash canonicalisation, cursor signing, redaction, validators) with no I/O | pytest, Hypothesis |
| **Integration** | ~30% | Repositories, UoW, RLS, triggers, outbox relay + consumers, rate limiter Lua, cache, migrations, API via `httpx.AsyncClient` + ASGI | pytest-asyncio, Testcontainers |
| **Contract** | small, broad | API vs OpenAPI; schema-driven fuzzing | schemathesis |
| **E2E** | ~5 flows | Browser through real stack | Playwright (frontend), k6 smoke |

Speed: one Postgres container per session; each test runs in a transaction rolled back, or a fresh schema from a template database for tests that need commits (outbox, advisory locks, concurrency). Goal: unit < 10 s, integration < 3 min.

## 2. Property-based tests (Hypothesis)
- **Asset/ticket state machines:** `RuleBasedStateMachine` driving real services and DB with random command sequences; invariants checked after every step (ADR-0012), including attempted illegal direct SQL updates.
- **SLA engine:** monotonicity, additivity, inverse relation, always-in-working-hours, pause/resume identity, DST and holiday generators (ADR-0013).
- **Depreciation:** SQL vs Python reference; never below salvage; monotone non-increasing.
- **Cursor round trip:** any page sequence concatenates to the full ordered set with no gaps or duplicates under concurrent inserts.
- **Hash chain:** any single-field mutation or row removal/reorder is detected by verify.
- **Policy:** `can()` agrees with the SQL scope predicate for random rows.
- Seeds are printed and failing examples saved in the Hypothesis database for CI replay.

## 3. Security and abuse-case tests
- **Authorisation matrix**, generated from the OpenAPI spec (`x-required-action`): every operation × role × (owner / not owner) → expected status; unknown operations fail the build.
- **RLS suite** (ADR-0010) including the "forgotten filter" repository and the meta-test over `information_schema`.
- **Token theft simulation**, JWT forgery cases, enumeration timing-shape test (status/body identical).
- **Audit log:** privilege failure tests, trigger tests, tamper-then-verify, golden-vector canonicalisation.
- **Guardrails for LLM:** injection corpus, PII leak assertions on the outbound payload, schema-escape attempts, validator bypass attempts.
- Tools: `bandit`, `pip-audit`, Trivy, `ruff` security rules (`S`), run as CI gates.

## 4. Contract tests
`schemathesis` runs stateful and property-based API tests from the live OpenAPI schema with auth, checking: no 5xx, response conforms to schema, error bodies are valid problem documents, idempotent methods are idempotent. Findings are fixed or documented with an explicit allow-list entry.

## 5. Performance guard tests
Query-budget tests per endpoint (ADR in 07 §6); N+1 regression test with varying page sizes; a small in-CI k6 smoke with thresholds (full load tests are manual/nightly).

## 6. Architecture fitness tests
`import-linter` contracts: layers (`routers → services → repositories`), module independence with the `api.py`-only rule, `platform` imports nothing from modules, vendor SDKs (`google.genai`, `redis`) imported only inside adapters, domain packages import no framework. Plus pytest meta-tests: every route has a policy action; every tenant table has forced RLS; every migration has a downgrade or an explicit irreversible marker; Python state table equals DB table.

## 7. Migration tests
Upgrade to head, downgrade to base, upgrade again; `alembic check` for drift; data-migration tests from seeded old-shape data; upgrade from the previous release's schema.

## 8. What is mocked, and why

| Mocked | Why | Not mocked |
|---|---|---|
| Gemini (MockProvider with recorded fixtures) | Free quota, determinism, offline CI | The validator, redaction, schema checks, breaker (real) |
| Wall clock (injected `Clock` port) | Deterministic SLA/expiry tests | Postgres `now()` in DB-behaviour tests (real) |
| Outbound HTTP other than LLM | None exist in v1 | — |
| Email/notifications | In-app only | — |

Never mocked: Postgres, Redis, the ASGI app, Argon2id (parameters lowered via test settings, not stubbed), JWT signing.

## 9. Coverage and quality gates (CI fails below)
- Line coverage ≥ 85% overall; ≥ 95% for `domain`, `identity` (auth), `platform/policy`, `audit`, `sla`; branch coverage reported.
- `ruff check`, `ruff format --check`, `mypy --strict` (src and tests), `import-linter`.
- No flaky tolerance: a test that fails intermittently is quarantined with a ticket within a day or fixed.

## 10. Frontend
Vitest + Testing Library for components and hooks (Zod parsing failure paths included); Playwright for two critical flows (ticket create→transition; asset assign/return with a stale-`If-Match` conflict) against the Compose stack; axe checks on main pages.
