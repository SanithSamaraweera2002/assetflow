"""Prometheus metrics: request rate, errors and duration (RED), pool and queue gauges, job counters.

One process-wide registry. Labels stay bounded on purpose: the route is the matched path template
(`/api/v1/tickets/{ticket_id}`), never the raw path, and no label carries a user, tenant or id.
"""

import time

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        r = self.registry
        self.http_requests = Counter(
            "af_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=r
        )
        self.http_duration = Histogram(
            "af_http_request_duration_seconds",
            "HTTP request duration",
            ["method", "route"],
            buckets=_BUCKETS,
            registry=r,
        )
        self.http_in_flight = Gauge(
            "af_http_requests_in_flight", "Requests being handled now", registry=r
        )
        self.db_pool = Gauge(
            "af_db_pool_connections", "Database pool connections", ["state"], registry=r
        )
        self.outbox_pending = Gauge(
            "af_outbox_pending_events", "Events waiting to be relayed", registry=r
        )
        self.outbox_oldest_age = Gauge(
            "af_outbox_oldest_pending_age_seconds",
            "Age of the oldest event not yet relayed (queue lag)",
            registry=r,
        )
        self.scrape_errors = Counter(
            "af_scrape_errors_total",
            "Gauges that could not be read at scrape time",
            ["source"],
            registry=r,
        )
        self.loop_runs = Counter(
            "af_worker_loop_runs_total",
            "Background loop iterations",
            ["loop", "outcome"],
            registry=r,
        )
        self.outbox_relayed = Counter(
            "af_outbox_relayed_total", "Events handed to the job queue", registry=r
        )
        self.events_delivered = Counter(
            "af_events_delivered_total",
            "Events processed by consumers",
            ["first_delivery"],
            registry=r,
        )
        self.triage_suggestions = Counter(
            "af_triage_suggestions_total",
            "Triage suggestions stored, by how they were produced",
            ["source"],
            registry=r,
        )
        self.report_cache = Counter(
            "af_report_cache_total",
            "Report cache lookups by outcome (hit, wait_hit, miss, error, bypass, bump_error)",
            ["outcome"],
            registry=r,
        )
        self.sla_breaches = Counter(
            "af_sla_breaches_marked_total", "SLA clocks marked breached", registry=r
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)


METRICS = Metrics()


class MetricsMiddleware:
    """Counts and times every HTTP request, labelled by the matched route template."""

    def __init__(self, app: ASGIApp, metrics: Metrics | None = None) -> None:
        self.app = app
        self.metrics = metrics or METRICS

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500
        started = time.perf_counter()

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        self.metrics.http_in_flight.inc()
        try:
            await self.app(scope, receive, capture)
        finally:
            self.metrics.http_in_flight.dec()
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            method = scope["method"]
            self.metrics.http_requests.labels(method, route, str(status)).inc()
            self.metrics.http_duration.labels(method, route).observe(time.perf_counter() - started)
