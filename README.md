# AssetFlow

IT asset and service-request management API: FastAPI, async SQLAlchemy, PostgreSQL 18, Redis 8.

Status: **Slice 1 (foundation)**. Design documents are in [docs/](docs/); start with [docs/01-architecture-overview.md](docs/01-architecture-overview.md).

## Quickstart (local)

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/).

```powershell
copy .env.example .env      # then fill in the generated secrets (see comments inside)
docker compose up -d --wait # Postgres on :55432, Redis on :56379
uv sync
uv run uvicorn assetflow.main:create_app --factory --port 8000 --no-access-log --log-config config/uvicorn_logging.json
```

Then open <http://localhost:8000/health/ready> and <http://localhost:8000/api/v1/docs>.

## Checks

```powershell
uv run ruff check . ; uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest --cov
```

Integration tests start their own Postgres and Redis with Testcontainers (Docker must be running).
