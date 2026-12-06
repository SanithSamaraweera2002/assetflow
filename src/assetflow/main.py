"""Application factory. Run with: uvicorn assetflow.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from assetflow import __version__
from assetflow.api import (
    assets,
    audit,
    auth,
    health,
    maintenance,
    metrics,
    notifications,
    reports,
    sla,
    teams,
    tickets,
    triage,
    users,
)
from assetflow.api.errors import install_domain_error_handlers
from assetflow.container import build_container
from assetflow.platform.config import Settings, load_settings
from assetflow.platform.db.checks import ensure_least_privilege_role
from assetflow.platform.http import install_http_stack
from assetflow.platform.logging import configure_logging
from assetflow.platform.resources import build_resources, close_resources


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    configure_logging(settings.log_level)
    log = structlog.get_logger()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resources = build_resources(settings)
        try:
            await ensure_least_privilege_role(resources.engine)
            app.state.resources = resources
            app.state.container = build_container(settings, resources)
            log.info("startup", env=settings.env, version=__version__)
            yield
        finally:
            await close_resources(resources)
            log.info("shutdown")

    app = FastAPI(
        title="AssetFlow API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/v1/docs" if settings.docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json" if settings.docs_enabled else None,
    )
    install_http_stack(app, settings)
    install_domain_error_handlers(app)
    app.include_router(health.router)
    app.include_router(metrics.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(assets.router)
    app.include_router(audit.router)
    app.include_router(tickets.router)
    app.include_router(notifications.router)
    app.include_router(sla.router)
    app.include_router(reports.router)
    app.include_router(triage.router)
    app.include_router(teams.router)
    app.include_router(maintenance.router)
    return app
