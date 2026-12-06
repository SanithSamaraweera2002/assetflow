"""Prometheus metrics: request RED, pool and queue gauges, and who may scrape them."""

import re
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from assetflow.platform.config import Settings
from assetflow.platform.metrics import METRICS
from tests.integration.helpers import TenantFixture, admin_token, bearer, make_tenant
from tests.integration.test_tickets_api import open_ticket

pytestmark = pytest.mark.integration

TOKEN = "scrape-token-for-tests-0123456789"


@pytest.fixture
async def scraper(
    integration_settings: Callable[..., Settings],
    client_factory: Callable[..., AsyncIterator[httpx.AsyncClient]],
) -> AsyncIterator[httpx.AsyncClient]:
    async for c in client_factory(integration_settings(metrics_token=TOKEN)):
        yield c


def sample(body: str, name: str, **labels: str) -> float:
    """Value of one series from the text exposition, 0 when it does not exist yet."""
    wanted = ",".join(f'{k}="{v}"' for k, v in sorted(labels.items()))
    for line in body.splitlines():
        m = re.fullmatch(r"(\w+)(?:\{(.*)\})? (\S+)", line)
        if m and m[1] == name and (m[2] or "") == wanted:
            return float(m[3])
    return 0.0


async def scrape(client: httpx.AsyncClient) -> str:
    response = await client.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200, response.text
    return response.text


async def test_endpoint_is_off_without_a_token_and_needs_it_otherwise(
    client: httpx.AsyncClient, scraper: httpx.AsyncClient
) -> None:
    assert (await client.get("/metrics")).status_code == 404  # not configured: pretend it is absent
    assert (await scraper.get("/metrics")).status_code == 401
    wrong = await scraper.get("/metrics", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401
    assert wrong.headers["www-authenticate"] == "Bearer"
    ok = await scraper.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("text/plain")
    assert ok.headers["cache-control"] == "no-store"


async def test_metrics_are_not_part_of_the_public_api_description(
    scraper: httpx.AsyncClient,
) -> None:
    schema = (await scraper.get("/api/v1/openapi.json")).json()
    assert "/metrics" not in schema["paths"]


async def test_requests_are_counted_by_route_template_not_by_raw_path(
    scraper: httpx.AsyncClient,
) -> None:
    before = await scrape(scraper)
    fake = "0197aaaa-bbbb-7ccc-8ddd-eeeeffff0000"
    for _ in range(3):
        await scraper.get(f"/api/v1/tickets/{fake}")  # 401: no token, still a counted request
    await scraper.get("/no/such/path")
    after = await scrape(scraper)
    route = "/api/v1/tickets/{ticket_id}"
    delta = sample(
        after, "af_http_requests_total", method="GET", route=route, status="401"
    ) - sample(before, "af_http_requests_total", method="GET", route=route, status="401")
    assert delta == 3
    assert fake not in after  # an id never becomes a label
    assert (
        sample(after, "af_http_requests_total", method="GET", route="unmatched", status="404") >= 1
    )
    assert sample(after, "af_http_request_duration_seconds_count", method="GET", route=route) >= 3
    assert sample(after, "af_http_requests_in_flight") >= 1  # the scrape itself


async def test_no_tenant_or_user_identity_leaks_into_labels(
    scraper: httpx.AsyncClient, integration_settings: Callable[..., Settings]
) -> None:
    tenant: TenantFixture = await make_tenant(integration_settings(), "metrics")
    token = await admin_token(scraper, tenant)
    await scraper.get("/api/v1/tickets", headers=bearer(token))
    body = await scrape(scraper)
    assert tenant.slug not in body
    assert str(tenant.tenant_id) not in body
    assert tenant.admin_email not in body


async def test_pool_and_queue_gauges_are_filled_at_scrape_time(
    scraper: httpx.AsyncClient, integration_settings: Callable[..., Settings]
) -> None:
    tenant = await make_tenant(integration_settings(), "metrics-queue")
    token = await admin_token(scraper, tenant)
    await open_ticket(scraper, token, title="Queue depth")
    body = await scrape(scraper)
    assert sample(body, "af_db_pool_connections", state="size") >= 1
    assert sample(body, "af_outbox_pending_events") >= 1  # no worker is running in this test
    assert sample(body, "af_outbox_oldest_pending_age_seconds") >= 0
    assert sample(body, "af_scrape_errors_total", source="outbox_lag") == 0


async def test_worker_counters_exist_and_move() -> None:
    before = METRICS.render().decode()
    METRICS.outbox_relayed.inc(2)
    METRICS.loop_runs.labels("outbox_relayed", "ok").inc()
    METRICS.triage_suggestions.labels("rules").inc()
    after = METRICS.render().decode()
    assert sample(after, "af_outbox_relayed_total") - sample(before, "af_outbox_relayed_total") == 2
    assert sample(after, "af_worker_loop_runs_total", loop="outbox_relayed", outcome="ok") >= 1
    assert sample(after, "af_triage_suggestions_total", source="rules") >= 1
