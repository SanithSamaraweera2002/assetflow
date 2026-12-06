# AssetFlow

An IT asset and service-request management API. Organisations track hardware and licences through their lifecycle, assign them to people, and keep a tamper-evident record of every change. Tenants are isolated from each other by the database itself.

**Stack:** Python 3.14 · FastAPI · SQLAlchemy 2 (async) · PostgreSQL 18 · Redis 8 · React 19 · TypeScript · Tailwind · Docker

## Status

| Area | State |
|---|---|
| Identity and access (login, refresh rotation, roles, user management) | Done |
| Multi-tenancy with PostgreSQL row-level security | Done |
| Assets: lifecycle state machine, assignment history, optimistic concurrency, idempotent writes | Done |
| Hash-chained audit log with a verification endpoint and external anchors | Done |
| Teams, maintenance records, licence seats | Done |
| Prometheus metrics (requests, pool, queue lag, worker jobs) | Done |
| Service requests (tickets): state machine, comments, attachment metadata, business-hours SLAs | Done |
| Background worker: transactional outbox, retrying consumers, in-app notifications | Done |
| Reports (asset counts, utilisation, warranty forecast, depreciation, ticket volume, SLA, MTTR) | Done |
| Ticket triage suggestions (Gemini or keyword rules) with guardrails | Done |
| Web dashboard (React): tickets, assets, users, reports, SLA settings, audit log, notifications | Done |

## Features

- **Roles:** `admin`, `technician`, `requester`, `auditor`, enforced from one policy table. Requesters only see assets they currently hold.
- **Authentication:** Argon2id passwords, short-lived EdDSA-signed access tokens (with a JWKS endpoint for key rotation), and rotating refresh tokens in an HttpOnly cookie. Re-using an old refresh token revokes the whole session family.
- **Tenant isolation:** every tenant table has forced row-level security. The API connects as a restricted database role that cannot bypass it, and refuses to start otherwise.
- **Asset lifecycle:** `procured → in_stock ⇄ assigned`, `in_repair`, `retired → disposed`. The rules are enforced in the domain code, the API, and the database (triggers and constraints), with a test that keeps the Python and SQL copies identical.
- **Safe writes:** `ETag`/`If-Match` optimistic concurrency, `Idempotency-Key` on create and state-changing commands, keyset pagination with signed cursors.
- **Teams, maintenance and licences:** staff group into teams; new tickets and SLA breaches notify the owning team (or the admins). Maintenance records open and close repairs and inspections, moving the asset to and from `in_repair`. Licence seats are capped by the database, whoever writes.
- **Audit trail:** append-only, per-tenant SHA-256 hash chain written by the database in the same transaction as the change; `GET /api/v1/audit/verify` recomputes the chain independently and reports the first broken entry. A chain on its own cannot show a rewrite by someone who recomputes every hash, so `python -m assetflow.cli audit-anchor` prints each tenant's newest link (the worker also logs them daily); keep those lines somewhere the database cannot reach and run `audit-check <file>` later to confirm the live chain still contains them.
- **Metrics:** set `AF_METRICS_TOKEN` (16+ characters) and scrape `GET /metrics` on the API with `Authorization: Bearer <token>`; without it the endpoint answers 404. It exposes request counts and durations by route template, database pool use, queue lag and, on the worker's port 9100 (inside the Compose network only), job and triage counters. No label holds a tenant, user or id.
- **Service requests:** `new → triaged → in_progress ⇄ waiting → resolved → closed`, enforced in the domain code, the API and the database. Requesters raise and follow their own tickets, answer questions, reopen or accept a fix; staff triage and work them. Internal comments are never shown to requesters.
- **Triage suggestions:** when a ticket is created, the worker proposes a category, priority and assignee. By default a keyword classifier does this; set `AF_TRIAGE_PROVIDER=gemini` and `AF_GEMINI_API_KEY` to use Gemini instead. Contact details are redacted before text leaves the process, the model has no tools, its answer must pass strict validation (assignee must be one the code offered, minimum confidence), and any failure falls back to the rules. Staff apply or dismiss the suggestion; nothing changes a ticket on its own. Use synthetic data only on the free tier.
- **SLAs:** per-priority response and resolution targets counted in business hours (tenant calendar, time zone, holidays). Clocks pause while a ticket is `waiting`, resume on reopen, and rescale when the priority changes. A worker sweep records breaches.
- **Events and notifications:** state changes write to a transactional outbox in the same transaction; a worker relays them through a Postgres-backed queue (Procrastinate) to idempotent consumers, with jittered exponential retries. Users get in-app notifications.
- **Reports:** asset counts by type and state, utilisation, warranty forecast by month, straight-line depreciation (admin and auditor only), ticket volume, SLA breach rates and mean time to resolve. Tenant-scoped, with `ETag` caching and a Redis cache (60 s, turned off with `AF_REPORT_CACHE_TTL_S=0`) that any write by the tenant invalidates at once; if Redis is down, reports are read from the database.
- **Operations:** structured JSON logs, request IDs, RFC 9457 problem responses, rate limiting (Redis), health and readiness probes, security headers.

## Quick start

Prerequisites: [Docker](https://docs.docker.com/get-docker/) and [uv](https://docs.astral.sh/uv/).

1. Create your environment file and fill in the generated values (every `<generate>` placeholder):

   ```bash
   cp .env.example .env
   python -c "import secrets;print(secrets.token_urlsafe(24))"   # run once per secret
   ```

   The JWT signing key is an Ed25519 key in PEM form, on one line with `\n` escapes:

   ```bash
   uv run python -c "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K; from cryptography.hazmat.primitives import serialization as s; print(K.generate().private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode().strip().replace(chr(10), '\\n'))"
   ```

2. Start everything (Postgres on `:55432`, Redis on `:56379`, a one-shot migration job, the API on `:8000`, the worker, and the web app on `:8080`):

   ```bash
   docker compose --profile app up -d --build --wait
   ```

3. Create a tenant and its first admin:

   ```bash
   export AF_ADMIN_PASSWORD='choose-a-long-password'
   docker compose --profile app run --rm --no-deps -e AF_ADMIN_PASSWORD migrate \
     python -m assetflow.cli tenant-create --slug acme --name "Acme Corp" --admin-email admin@acme.test
   ```

4. Log in and call the API:

   ```bash
   curl -s -X POST http://localhost:8000/api/v1/auth/login \
     -H 'Content-Type: application/json' -H 'X-AF-CSRF: 1' \
     -d '{"tenant":"acme","email":"admin@acme.test","password":"choose-a-long-password"}'
   ```

   Interactive API docs: <http://localhost:8000/api/v1/docs> · readiness: <http://localhost:8000/health/ready>

5. Open the web app at <http://localhost:8080> and sign in with workspace `acme` and the admin you created. To fill it with sample users, assets and tickets (all synthetic):

   ```bash
   python scripts/seed_demo.py --tenant acme --email admin@acme.test --password 'choose-a-long-password'
   ```

### Running the web app from source

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173, proxies /api to the API on :8000
```

Use `http://localhost:5173` (not `127.0.0.1`) so the browser origin matches the API's `AF_CORS_ORIGINS`. Other scripts: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`.

### Running the API from source

```bash
docker compose up -d --wait      # only Postgres and Redis
uv sync
uv run python -m assetflow.cli db-prepare
uv run uvicorn assetflow.main:create_app --factory --port 8000
uv run python -m assetflow.cli worker      # in a second terminal: notifications and SLA breaches
```

## A short tour of the API

All routes are under `/api/v1`. State changes are commands on sub-resources, never a PATCH of `state`.

| Resource | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `/auth/refresh`, `/auth/logout`, `GET /auth/jwks` |
| Users | `GET/POST /users`, `GET/PATCH /users/{id}`, `GET /me` |
| Assets | `GET/POST /assets`, `GET/PATCH /assets/{id}`, `GET /assets/{id}/history` |
| Lifecycle | `POST /assets/{id}/transitions`, `POST /assets/{id}/assignments`, `POST /assets/{id}/assignments/current/return`, `GET /assets/{id}/assignments`, `GET /me/assets` |
| Audit | `GET /audit`, `GET /audit/verify` |
| Tickets | `GET/POST /tickets`, `GET/PATCH /tickets/{id}`, `POST /tickets/{id}/transitions`, `GET /tickets/{id}/events` |
| Comments, attachments | `GET/POST /tickets/{id}/comments`, `GET/POST /tickets/{id}/attachments` (metadata only) |
| Notifications | `GET /me/notifications`, `POST /me/notifications/{id}/read` |
| Reports | `GET /reports/asset-state-counts`, `/utilisation`, `/warranty-forecast`, `/depreciation`, `/ticket-volume`, `/sla`, `/mttr` |
| SLA settings | `GET/PUT /sla/calendar`, `GET/PUT /sla/policies` |

Mutating asset requests need `If-Match: "v<version>"` (the `ETag` from the last read). Add `Idempotency-Key: <uuid>` to retry safely.

## Architecture

A modular monolith: one deployable, with module boundaries enforced in CI by import-linter.

```
src/assetflow/
  platform/    shared kernel: config, database, unit of work, policy, pagination, rate limiting
  modules/     identity · assets · audit · tickets · sla · notifications · reporting · triage
  worker.py    outbox relay, event consumers, SLA sweep (python -m assetflow.cli worker)
  api/         HTTP layer: routers, schemas, error mapping
frontend/      React single-page app (Vite, Tailwind, Radix-based components, TanStack Query)
  migrations/  Alembic revisions (raw SQL for RLS, triggers, constraints)
```

Read more in [docs/](docs/): start with the [architecture overview](docs/01-architecture-overview.md), then the [decision records](docs/02-adr/README.md), [data model](docs/04-data-model.md), [API design](docs/05-api-design.md) and [security threat model](docs/06-security-threat-model.md). Operations: [backup and recovery runbook](docs/10-backup-and-recovery.md).

## Development

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy                # strict
uv run lint-imports        # architecture contracts
uv run pytest --cov        # needs Docker: tests start real PostgreSQL and Redis
```

Frontend: `cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build`.

Integration tests use Testcontainers (no mocks or SQLite stand-ins). CI also runs Bandit, pip-audit, a Trivy image scan and generates a CycloneDX SBOM.

## Configuration

All settings are environment variables prefixed `AF_` (see [.env.example](.env.example)). The API needs a restricted database role (`AF_DATABASE_URL`); migrations and tenant provisioning use a separate owner URL (`AF_MIGRATION_DATABASE_URL`) that the API never receives.

## License

[MIT](LICENSE)
