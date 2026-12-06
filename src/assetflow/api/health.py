"""Liveness (process is up) and readiness (dependencies reachable) probes."""

import asyncio
from collections.abc import Awaitable
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import text

from assetflow.platform.db.checks import migrations_current
from assetflow.platform.errors import ProblemError
from assetflow.platform.resources import Resources

router = APIRouter(prefix="/health", tags=["ops"])
log = structlog.get_logger()
_CHECK_TIMEOUT_S = 2.0


def get_resources(request: Request) -> Resources:
    resources: Resources = request.app.state.resources
    return resources


async def _check(name: str, probe: Awaitable[object]) -> tuple[str, bool]:
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_S):
            await probe
    except Exception as exc:
        log.warning("readiness_check_failed", check=name, error_type=type(exc).__name__)
        return name, False
    return name, True


async def _ping_database(resources: Resources) -> None:
    async with resources.engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _require_current(resources: Resources) -> None:
    if not await migrations_current(resources.engine):
        raise RuntimeError("database schema is not at the expected revision")


@router.get("/live", summary="Liveness probe", operation_id="health_live")
async def live(response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}


@router.get("/ready", summary="Readiness probe", operation_id="health_ready")
async def ready(
    response: Response, resources: Annotated[Resources, Depends(get_resources)]
) -> dict[str, object]:
    response.headers["Cache-Control"] = "no-store"
    results = dict(
        await asyncio.gather(
            _check("database", _ping_database(resources)),
            _check("redis", resources.redis.ping()),
            _check("migrations", _require_current(resources)),
        )
    )
    checks = {name: "ok" if healthy else "unavailable" for name, healthy in results.items()}
    if not all(results.values()):
        raise ProblemError(
            503,
            "health.not_ready",
            "Service not ready",
            "One or more dependencies are unavailable.",
            extra={"checks": checks},
            headers={"Cache-Control": "no-store", "Retry-After": "5"},
        )
    return {"status": "ready", "checks": checks}
