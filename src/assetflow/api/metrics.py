"""Prometheus scrape endpoint. Off unless a token is configured; never in the OpenAPI schema."""

import asyncio
import hmac

import structlog
from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from assetflow.platform.errors import ProblemError
from assetflow.platform.metrics import CONTENT_TYPE, METRICS
from assetflow.platform.resources import Resources

router = APIRouter(tags=["ops"], include_in_schema=False)
log = structlog.get_logger()


async def _read_gauges(resources: Resources) -> None:
    pool = resources.engine.pool
    METRICS.db_pool.labels("size").set(pool.size())  # type: ignore[attr-defined]
    METRICS.db_pool.labels("checked_out").set(pool.checkedout())  # type: ignore[attr-defined]
    METRICS.db_pool.labels("overflow").set(max(pool.overflow(), 0))  # type: ignore[attr-defined]
    try:
        async with asyncio.timeout(2):
            async with resources.engine.connect() as connection:
                row = (await connection.execute(text("SELECT * FROM af_outbox_lag()"))).one()
        METRICS.outbox_pending.set(row.pending)
        METRICS.outbox_oldest_age.set(row.oldest_age_s)
    except Exception as exc:
        METRICS.scrape_errors.labels("outbox_lag").inc()
        log.warning("metrics_gauge_failed", source="outbox_lag", error_type=type(exc).__name__)


@router.get("/metrics")
async def scrape(request: Request) -> Response:
    token = request.app.state.container.settings.metrics_token
    if token is None:
        raise ProblemError(404, "not_found", "Not found")
    offered = request.headers.get("authorization", "")
    if not hmac.compare_digest(offered.encode(), f"Bearer {token.get_secret_value()}".encode()):
        raise ProblemError(
            401,
            "auth.unauthenticated",
            "Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    await _read_gauges(request.app.state.resources)
    return Response(
        METRICS.render(), media_type=CONTENT_TYPE, headers={"Cache-Control": "no-store"}
    )
