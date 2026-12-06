# ADR-0002: Runtime stack, versions, async end to end

**Status:** Accepted

## Context
The project targets Python 3.13+, FastAPI, SQLAlchemy 2.x async, Pydantic v2, uv. Versions were verified on 2026-12-06 rather than assumed.

## Verification evidence (spike, `uv pip install --only-binary :all:` on CPython 3.14.6)
All installed from prebuilt wheels and imported successfully, including an Argon2id hash/verify round trip and SQLAlchemy async engine construction:

| Package | Version | | Package | Version |
|---|---|---|---|---|
| Python | 3.14.6 | | psycopg | 3.3.9 |
| FastAPI | 0.165.2 | | redis-py | 8.2.0 |
| SQLAlchemy | 2.1.10 | | PyJWT | 2.15.1 |
| Alembic | 1.20.1 | | argon2-cffi | 25.1.0 |
| Pydantic | 2.14.4 | | Procrastinate | 3.12.0 |
| asyncpg | 0.32.0 | | google-genai | 3.7.0 |
| schemathesis | 4.35.0 | | hypothesis | 6.170.29 |
| pytest-asyncio | 1.5.0 | | testcontainers | 4.15.0 |
| mypy | 2.4.1 | | ruff | 0.17.6 |
| import-linter | 2.17 | | OpenTelemetry SDK | 1.46.1 |

Infrastructure images pulled and checked: PostgreSQL **18.7**, Redis **8.12.1**.

**Verification notes:** SQLAlchemy 2.1 behavioural changes versus 2.0 (read the migration notes while writing the first repository); that the full test suite and mypy strict pass on 3.14 (a failure triggers the 3.13.14 fallback, also installed).

## Options
- Python 3.13.14 (conservative) vs **3.14.6** (current). Both installed.
- Sync (psycopg + threadpool) vs **async** (asyncpg).

## Decision
- **Python 3.14.6**, with 3.13.14 as the CI matrix's second entry so a regression is visible early.
- **Async end to end**: uvicorn → FastAPI → SQLAlchemy `AsyncSession` over asyncpg → redis-py asyncio. No blocking calls on the event loop; CPU-bound work (Argon2id) runs in a bounded thread pool.
- Procrastinate's worker uses psycopg 3 (its supported driver); the app uses asyncpg. Two drivers is a known cost, accepted because each is the best-supported choice for its job.
- Dependencies pinned by `uv.lock`, installed with `uv sync --frozen`.

## Consequences
- High concurrency for I/O-bound work on one process; pool sizing becomes a tuned, documented parameter (07-performance-plan).
- Every library must be async-capable; sync-only libraries are wrapped with `asyncio.to_thread` and flagged in code review.
- Async makes N+1 and forgotten `await` mistakes subtler; query-budget tests and mypy strict mitigate this.

## Trade-offs
Python 3.14 is new; some tooling may lag. The 3.13 matrix entry bounds the risk. Async adds cognitive load versus sync for little benefit at 50 req/s, but async is the idiomatic FastAPI stack and keeps the door open for streaming and many concurrent connections.
