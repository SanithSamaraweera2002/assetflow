# 09 — Technology Choices

Versions verified 2026-12-06 (registry queries and wheel-only install on CPython 3.14.6; see ADR-0002, ADR-0016).

| Area | Choice (version) | Why | Alternative rejected, and why |
|---|---|---|---|
| Language | Python 3.14.6 (3.13.14 in CI matrix) | Current stable; `uuid.uuid7`, better typing; all deps have wheels | 3.13 only: safer but older; 3.15 is beta |
| Package mgmt | uv 0.11.29, `uv.lock` | Fast, reproducible, hashes, one tool for Python + venv | pip-tools/Poetry: slower, more config |
| Web framework | FastAPI 0.165.2, uvicorn 0.55 | Async, OpenAPI native, DI via `Depends`, Pydantic integration | Django/DRF: heavier, ORM not SQLAlchemy; Litestar: smaller ecosystem |
| Validation | Pydantic 2.14 (strict) | Rust core, JSON Schema output also used for LLM schema | dataclasses+manual: no schema, no coercion rules |
| ORM / DB access | SQLAlchemy 2.1 async + asyncpg 0.32 | Mature, explicit, typed 2.x style, best async PG driver | SQLModel: thin wrapper, less control; raw SQL only: more boilerplate; Tortoise: smaller community |
| Migrations | Alembic 1.20 | Native to SQLAlchemy; supports hand-written DDL (triggers, RLS) | Atlas/Flyway: extra toolchain |
| Database | PostgreSQL 18.7 | RLS, partial indexes, advisory locks, native `uuidv7()`, `SKIP LOCKED`, `jsonb` | MySQL: no RLS; MongoDB: weak relational integrity for this domain |
| Cache / limiter | Redis 8.12 + redis-py 8.2 | Atomic Lua, TTLs, ubiquitous | Memcached: no scripting; in-process: wrong across workers; Valkey: equivalent, noted as swap |
| Queue | Procrastinate 3.12 (Postgres) | Transactional with outbox, no extra infra, retries/locks built-in | Celery+RabbitMQ: heavier; arq: Redis durability, maintenance-only; Kafka: overkill |
| Auth crypto | argon2-cffi 25.1 (Argon2id), PyJWT 2.15 (EdDSA) | OWASP-recommended hashing; small, auditable JWT lib | bcrypt: weaker vs GPU; Authlib/python-jose: bigger surface, python-jose is poorly maintained |
| HTTP client | httpx 0.29 | Async, timeouts, transport mocking | aiohttp: fine, but httpx integrates with test tooling |
| LLM | google-genai 3.7 (Gemini free tier) behind a port | $0 for development; function calling + structured output (to be verified live) | Anthropic/OpenAI: paid; Ollama: weak on 15.7 GB laptop, meaningless cost metrics |
| Observability | OpenTelemetry SDK 1.46, structlog 26.1 | Vendor-neutral traces/metrics; JSON logs with correlation IDs | Vendor SDKs: lock-in; stdlib logging only: no structure |
| Testing | pytest 9.2, pytest-asyncio 1.5, Hypothesis 6.170, schemathesis 4.35, testcontainers 4.15 | Real services, property and contract tests | unittest: verbose; SQLite fixtures: wrong semantics (RLS, triggers) |
| Lint/type | ruff 0.17 (lint+format), mypy 2.4 `--strict`, import-linter 2.17 | Single fast linter; strict typing; enforced boundaries | flake8+black+isort: slower, three tools; pyright: also valid, mypy has the better plugin story for SQLAlchemy/Pydantic |
| Security tooling | bandit 1.9, pip-audit 2.10, Trivy 0.77, CycloneDX SBOM, Dependabot | Covers code, deps, image, inventory | Snyk/commercial: cost; fine as a supplement |
| Frontend | React 19.3, Vite 8.4, TypeScript 6.0.3 (pinned), TanStack Query 5, Zod 4, pnpm 12 | Required stack; TS 7 blocked by typescript-eslint peer range | TS 7: unsupported toolchain today; Next.js: SSR not needed; Redux: server-state is Query's job |
| FE tests | Vitest 5, Testing Library, Playwright 1.65 | Fast units; real-browser critical flows | Cypress: comparable, Playwright is the chosen standard |
| Load test | k6 2.4 | Thresholds as code, scriptable in JS, CI-friendly | Locust: Python but heavier per VU; wrk: no scenarios |
| Containers | Docker 29.8, Compose v5.6, multi-stage non-root image | Parity local ↔ CI ↔ prod | Podman: fine, Docker Desktop already present |
| CI/CD | GitHub Actions (+ `gh` 2.106) | Required; free for public repos | GitLab CI: same ideas |
| Deploy (v1) | Local Compose + image published to GHCR | No free-tier lock-in or data residency concerns; limits of free hosts change | Fly.io/Render: optional later, needs managed PG/Redis |

## Configuration and secrets
`pydantic-settings` loads from environment (and `.env` for dev only, git-ignored). Validation at boot: required secrets present and long enough, JWT keys parse, DB role flags correct, CORS origins well-formed. Failure aborts startup with a message that names the field, never its value.

## Runtime topology
Compose services: `api`, `worker`, `postgres`, `redis`, `otel-collector`. Host ports for Postgres/Redis are 55432/56379 to avoid clashing with common local services on 5432/6379.
