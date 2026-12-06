# AssetFlow

IT asset and service-request management API: FastAPI, async SQLAlchemy, PostgreSQL 18, Redis 8.

Status: **Slice 2 (identity and auth)**. Design documents are in [docs/](docs/); start with [docs/01-architecture-overview.md](docs/01-architecture-overview.md).

## Quickstart (local)

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/).

```powershell
copy .env.example .env      # then fill in the generated secrets (see comments inside)
docker compose up -d --wait # Postgres on :55432, Redis on :56379
uv sync
uv run uvicorn assetflow.main:create_app --factory --port 8000 --no-access-log --log-config config/uvicorn_logging.json
```

Then open <http://localhost:8000/health/ready> and <http://localhost:8000/api/v1/docs>.

Full stack in containers (one-shot `migrate` job with owner credentials, then the API as the restricted `assetflow_app` role):

```powershell
docker compose --profile app up -d --build --wait
$env:AF_ADMIN_PASSWORD = '<choose a password>'
docker compose --profile app run --rm --no-deps -e AF_ADMIN_PASSWORD migrate python -m assetflow.cli tenant-create --slug acme --name Acme --admin-email admin@acme.test
```

Log in with `POST /api/v1/auth/login` (JSON `tenant`, `email`, `password`; header `X-AF-CSRF: 1`). Without Docker for the app, run `uv run python -m assetflow.cli db-prepare` first.

## Checks

```powershell
uv run ruff check . ; uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest --cov
```

Integration tests start their own Postgres and Redis with Testcontainers (Docker must be running).
