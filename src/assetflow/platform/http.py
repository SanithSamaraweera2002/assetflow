"""Installs the cross-cutting HTTP stack (errors, CORS, size limit, request context) on an app."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from assetflow.platform.config import Settings
from assetflow.platform.errors import install_error_handlers
from assetflow.platform.metrics import MetricsMiddleware
from assetflow.platform.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from assetflow.platform.report_cache import ReportEpochMiddleware

_ALLOWED_HEADERS = [
    "Authorization",
    "Content-Type",
    "If-Match",
    "If-None-Match",
    "Idempotency-Key",
    "X-Request-ID",
    "X-AF-CSRF",
]
_EXPOSED_HEADERS = [
    "ETag",
    "X-Request-ID",
    "Retry-After",
    "RateLimit-Limit",
    "RateLimit-Remaining",
    "RateLimit-Reset",
]


def install_http_stack(app: FastAPI, settings: Settings) -> None:
    install_error_handlers(app)
    # add_middleware wraps: the last one added is outermost.
    app.add_middleware(ReportEpochMiddleware)  # innermost: sees the principal the route resolved
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=_ALLOWED_HEADERS,
        expose_headers=_EXPOSED_HEADERS,
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware, hsts=settings.hsts_enabled)
    app.add_middleware(MetricsMiddleware)  # outermost: also counts requests the others reject
