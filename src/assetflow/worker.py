"""Background worker: relays outbox events into the Procrastinate queue and runs consumers.

Delivery is at-least-once. The relay defers a job and only then marks the event published, so a
crash in between re-defers it; consumers record `(consumer, event_id)` in `processed_events` in
the same transaction as their effects, which makes a repeat a no-op.
"""

import asyncio
import contextlib
import random
from typing import Any
from uuid import UUID

import structlog
from procrastinate import App, BaseRetryStrategy, PsycopgConnector, RetryDecision
from procrastinate.jobs import Job
from prometheus_client import start_http_server
from sqlalchemy import text

from assetflow.container import Container, build_container
from assetflow.modules.notifications.api import CONSUMER as NOTIFICATIONS
from assetflow.modules.notifications.api import NotificationService
from assetflow.modules.tickets.api import ticket_brief
from assetflow.platform.config import Settings, load_settings
from assetflow.platform.metrics import METRICS
from assetflow.platform.resources import build_resources, close_resources

log = structlog.get_logger()

MAX_ATTEMPTS = 6
RELAY_BATCH = 100
RELAY_INTERVAL_S = 1.0
SWEEP_INTERVAL_S = 30.0
PURGE_INTERVAL_S = 3600.0
ANCHOR_INTERVAL_S = 86400.0


class JitteredBackoff(BaseRetryStrategy):
    """Exponential backoff (2, 4, 8, ... seconds) with +-25% jitter, then the job stays failed."""

    def __init__(self, max_attempts: int = MAX_ATTEMPTS, base_s: float = 2.0) -> None:
        self.max_attempts = max_attempts
        self.base_s = base_s

    def delay(self, attempts: int) -> float:
        return float(self.base_s * (2**attempts) * random.uniform(0.75, 1.25))  # noqa: S311  # nosec B311 - retry jitter, not security

    def get_retry_decision(self, *, exception: BaseException, job: Job) -> RetryDecision | None:
        if job.attempts + 1 >= self.max_attempts:
            return None  # a failed job is the dead letter: visible, inspectable, retryable by hand
        return RetryDecision(retry_in={"seconds": int(self.delay(job.attempts))})


def psycopg_conninfo(database_url: str) -> str:
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def make_app(settings: Settings) -> App:
    return App(
        connector=PsycopgConnector(
            conninfo=psycopg_conninfo(settings.database_url.get_secret_value())
        )
    )


_container: Container | None = None


def container() -> Container:
    if _container is None:
        raise RuntimeError("worker container not initialised")
    return _container


async def deliver(event_id: UUID, tenant_id: UUID) -> bool:
    """Run every consumer for one event. Returns False when it had already been handled."""
    async with container().uow_factory(tenant_id) as uow:
        claimed = await uow.session.execute(
            text(
                "INSERT INTO processed_events (consumer, event_id, tenant_id) "
                "VALUES (:c, :e, :t) ON CONFLICT DO NOTHING"
            ),
            {"c": NOTIFICATIONS, "e": event_id, "t": tenant_id},
        )
        if not claimed.rowcount:  # type: ignore[attr-defined]
            return False
        row = (
            await uow.session.execute(
                text("SELECT type, payload FROM outbox_events WHERE id = :e"), {"e": event_id}
            )
        ).one()
        await NotificationService.handle(uow.session, tenant_id, event_id, row.type, row.payload)
    return True


async def triage_new_ticket(event_id: UUID, tenant_id: UUID) -> bool:
    """Propose a classification for a newly created ticket (never blocks ticket creation)."""
    async with container().uow_factory(tenant_id) as uow:
        row = (
            await uow.session.execute(
                text("SELECT type, payload FROM outbox_events WHERE id = :e"), {"e": event_id}
            )
        ).one()
    if row.type != "ticket.created":
        return False
    return await container().triage.suggest(tenant_id, UUID(row.payload["ticket_id"]), event_id)


def register(app: App) -> None:
    @app.task(name="deliver_event", retry=JitteredBackoff())
    async def deliver_event(event_id: str, tenant_id: str) -> None:
        handled = await deliver(UUID(event_id), UUID(tenant_id))
        await triage_new_ticket(UUID(event_id), UUID(tenant_id))
        METRICS.events_delivered.labels(str(handled).lower()).inc()
        log.info("event_delivered", event_id=event_id, first_delivery=handled)


async def relay_once(app: App, limit: int = RELAY_BATCH) -> int:
    """Defer one job per unpublished event, then mark them published."""
    uow_factory = container().uow_factory
    async with uow_factory(None) as uow:
        rows = (
            await uow.session.execute(
                text("SELECT id, tenant_id FROM af_outbox_claim(:n)"), {"n": limit}
            )
        ).all()
    if not rows:
        return 0
    METRICS.outbox_relayed.inc(len(rows))
    for row in rows:
        await app.configure_task("deliver_event").defer_async(
            event_id=str(row.id), tenant_id=str(row.tenant_id)
        )
    async with uow_factory(None) as uow:
        await uow.session.execute(
            text("SELECT af_outbox_mark_published(:ids)"), {"ids": [r.id for r in rows]}
        )
    return len(rows)


async def purge_once() -> int:
    """Delete expired operational rows: dead refresh-token families, old idempotency keys, ..."""
    async with container().uow_factory(None) as uow:
        row = (
            await uow.session.execute(
                text(
                    "SELECT * FROM af_purge_expired("
                    "interval '1 day', interval '24 hours', interval '30 days', interval '90 days')"
                )
            )
        ).one()
    return int(sum(row))


async def sweep_once() -> int:
    marked = int(await container().sla.sweep(ticket_brief))
    METRICS.sla_breaches.inc(marked)
    if marked:  # breaches change the SLA report and no API request saw them
        for tenant_id in await container().audit.tenant_ids():
            await container().report_cache.bump(tenant_id)
    return marked


async def anchor_once() -> int:
    """Log each tenant's newest audit link. Logs live outside the database, so a rewrite shows."""
    anchors = await container().audit.anchors()
    for a in anchors:
        log.info(
            "audit_anchor",
            tenant_id=str(a.tenant_id),
            seq=a.seq,
            row_hash=a.row_hash,
            entry_at=a.occurred_at.isoformat(),
        )
    return len(anchors)


async def _loop(name: str, interval_s: float, step: Any) -> None:
    while True:
        try:
            done = await step()
            METRICS.loop_runs.labels(name, "ok").inc()
            if done:
                log.info(name, count=done)
        except Exception:
            METRICS.loop_runs.labels(name, "error").inc()
            log.exception(f"{name}_failed")
        await asyncio.sleep(interval_s)


async def run(settings: Settings | None = None) -> None:
    global _container  # noqa: PLW0603
    settings = settings or load_settings()
    resources = build_resources(settings)
    _container = build_container(settings, resources)
    app = make_app(settings)
    register(app)
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port, registry=METRICS.registry)
    background = [
        asyncio.create_task(_loop("outbox_relayed", RELAY_INTERVAL_S, lambda: relay_once(app))),
        asyncio.create_task(_loop("sla_breaches_marked", SWEEP_INTERVAL_S, sweep_once)),
        asyncio.create_task(_loop("expired_rows_purged", PURGE_INTERVAL_S, purge_once)),
        asyncio.create_task(_loop("audit_anchors_logged", ANCHOR_INTERVAL_S, anchor_once)),
    ]
    try:
        async with app.open_async():
            await app.run_worker_async(wait=True, install_signal_handlers=False)
    finally:
        for task in background:
            task.cancel()
        for task in background:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await container().triage.aclose()
        await close_resources(resources)
