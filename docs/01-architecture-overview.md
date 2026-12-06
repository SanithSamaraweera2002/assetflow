# 01 — Architecture Overview

Decisions referenced as `ADR-nnnn` live in [02-adr/](02-adr/README.md).

## 1. System context

```mermaid
flowchart LR
    req([Requester]) --> spa
    tech([Technician]) --> spa
    adm([Admin]) --> spa
    aud([Auditor]) --> spa
    spa[React SPA] -->|HTTPS JSON /api/v1| api[AssetFlow API]
    api -->|SQL| pg[(PostgreSQL 18)]
    api -->|cache, rate limit| rd[(Redis 8)]
    api -.->|HTTPS, circuit breaker| llm[[Gemini API<br/>external]]
    api -.->|OTLP| otel[(OTel collector)]
```

Only the LLM and the telemetry sink are external. Both are optional at runtime: triage degrades to the rules engine, telemetry to stdout logs.

## 2. Containers

```mermaid
flowchart TB
    subgraph Browser
      spa[React 19 SPA<br/>access token in memory]
    end
    subgraph "Docker Compose"
      api[API process<br/>FastAPI + uvicorn]
      worker[Worker process<br/>Procrastinate: outbox relay,<br/>triage, report refresh, SLA sweep]
      pg[(PostgreSQL 18<br/>app data, outbox, job queue,<br/>audit chain, RLS)]
      rd[(Redis 8<br/>cache, rate limit, locks)]
      otel[OTel collector]
    end
    spa --> api
    api --> pg
    api --> rd
    worker --> pg
    worker --> rd
    worker -.-> llm[[Gemini]]
    api -.-> otel
    worker -.-> otel
```

- **API and worker are the same codebase and image**, started with different commands. This is the extraction seam for later scaling.
- **Redis holds no source-of-truth data.** Losing it costs cache warmth and resets rate-limit windows, nothing else (ADR-0007). The job queue is in Postgres (ADR-0008) so jobs commit atomically with the state change.

## 3. Components (modular monolith)

```mermaid
flowchart TB
    subgraph api_layer[HTTP layer - thin]
      routers[Routers + schemas + error handlers]
      deps[Dependencies: auth, tenant, policy, idempotency, rate limit]
    end
    subgraph modules[Business modules - each: domain / service / repository / api.py]
      identity[identity<br/>users, teams, tokens]
      assets[assets<br/>lifecycle FSM, assignments, maintenance]
      tickets[tickets<br/>workflow, comments, attachments meta]
      sla[sla<br/>business calendar, timers]
      triage[triage<br/>LLM, rules, eval]
      reporting[reporting<br/>read models]
      audit[audit<br/>hash chain]
    end
    subgraph platform[platform - shared kernel, no business rules]
      db[db: engine, UoW, RLS session]
      outbox[outbox + queue]
      cache[cache + ETag]
      ratelimit[rate limiter]
      obs[logging, tracing, metrics]
      config[settings, boot validation]
    end
    routers --> deps --> modules
    modules --> platform
    tickets --> sla
    tickets -.event.-> triage
    assets -.event.-> audit
    tickets -.event.-> audit
    modules -.event.-> reporting
```

**Dependency rules** (enforced by `import-linter` in CI, see 08-testing-strategy):
1. `platform` imports nothing from modules.
2. A module may import another module only through that module's `api.py` (public interface and DTOs), never its internals.
3. Allowed direct edges: `tickets → sla`, `tickets → identity.api`, `assets → identity.api`. Everything else goes through events.
4. `reporting` reads its own tables only; it never queries other modules' tables (ADR-0014).
5. Routers import services, never repositories or ORM models.

## 4. Request lifecycle

```mermaid
sequenceDiagram
    participant C as Client
    participant M as Middleware stack
    participant R as Router
    participant P as Policy layer
    participant S as Service
    participant U as Unit of Work
    participant DB as Postgres
    C->>M: HTTPS request
    M->>M: size limit, request-id, security headers, CORS
    M->>M: rate limit (Redis Lua)
    M->>R: forward
    R->>R: authenticate JWT (kid lookup), parse + validate (Pydantic strict)
    R->>P: authorize(actor, action, resource)
    P-->>R: allow or 403 problem
    R->>S: command/query DTO
    S->>U: begin (SET LOCAL app.tenant_id)
    U->>DB: queries (parameterised, RLS active)
    S->>U: record domain events
    U->>DB: write outbox rows + audit row in same tx
    U->>DB: COMMIT
    S-->>R: result DTO
    R-->>C: JSON, ETag, problem+json on error
```

One transaction per request. Domain events, outbox rows and the audit entry commit atomically with the state change (ADR-0008, ADR-0011).

## 5. Data flow: write path to read model

```mermaid
flowchart LR
    cmd[Command e.g. transition ticket] --> tx[(Single DB transaction:<br/>state row, history row,<br/>outbox event, audit entry)]
    tx --> relay[Outbox relay<br/>SKIP LOCKED poll]
    relay --> jobs[Procrastinate jobs]
    jobs --> c1[Cache invalidation]
    jobs --> c2[Triage]
    jobs --> c3[Report refresh]
    jobs --> c4[Notification row]
    jobs -->|retries exhausted| dlq[(dead_letter table)]
```

Consumers are idempotent: each records `(consumer, event_id)` in `processed_events` inside its own transaction (ADR-0008).

## 6. Deployment view (local and CI)

| Piece | Local | CI |
|---|---|---|
| Postgres | Compose, host port 55432 | Testcontainers (random port) |
| Redis | Compose, host port 56379 | Testcontainers |
| API / worker | `uv run` or Compose | Docker image built, scanned (Trivy), SBOM (CycloneDX) |
| LLM | Gemini free tier or mock | Mock provider only |

DB roles: `assetflow_owner` (migrations, owns tables), `assetflow_app` (runtime; no `BYPASSRLS`, not owner; INSERT-only on `audit_log`). See 04-data-model and ADR-0010.

## 7. Cross-cutting concerns

| Concern | Mechanism | Doc |
|---|---|---|
| AuthN/AuthZ | EdDSA JWT + rotating refresh; one policy layer | ADR-0005, ADR-0006 |
| Errors | RFC 9457 `application/problem+json` | 05-api-design |
| Observability | structlog JSON, correlation ID, OpenTelemetry | 07-performance-plan |
| Config | pydantic-settings, validated at boot, fail fast | 09-technology-choices |
| Resilience | timeouts, retries with jitter, circuit breaker around LLM, graceful shutdown | 07, ADR-0009 |

## 8. Extraction path (why a monolith is not a dead end)

Each module exposes `api.py` and communicates asynchronously via outbox events. To extract (e.g. `triage` first, because it is the most independent and failure-prone):
1. Replace in-process `api.py` calls with an HTTP/gRPC client behind the same interface.
2. Give the module its own schema and DB role; it already owns its tables and has no cross-module foreign keys (only IDs).
3. Swap the Postgres-backed queue for a broker; outbox relay publishes there.
Cost: distributed tracing becomes mandatory, transactions across modules become sagas. Neither is needed at stated scale (00-requirements §4).
