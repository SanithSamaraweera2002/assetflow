from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from asgi_lifespan import LifespanManager

from assetflow.main import create_app
from assetflow.platform.config import Settings

pytestmark = pytest.mark.integration


async def _client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@pytest.fixture
async def healthy(
    make_settings: Callable[..., Settings], postgres_url: str, redis_url: str
) -> AsyncIterator[httpx.AsyncClient]:
    settings = make_settings(database_url=postgres_url, redis_url=redis_url)
    async for client in _client(settings):
        yield client


@pytest.fixture
async def redis_down(
    make_settings: Callable[..., Settings], postgres_url: str
) -> AsyncIterator[httpx.AsyncClient]:
    settings = make_settings(database_url=postgres_url, redis_url="redis://127.0.0.1:1/0")
    async for client in _client(settings):
        yield client


async def test_live(healthy: httpx.AsyncClient) -> None:
    response = await healthy.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["cache-control"] == "no-store"


async def test_ready_with_real_postgres_and_redis(healthy: httpx.AsyncClient) -> None:
    response = await healthy.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok", "redis": "ok"}}


async def test_ready_reports_unavailable_dependency_without_leaking_errors(
    redis_down: httpx.AsyncClient,
) -> None:
    response = await redis_down.get("/health/ready")
    body = response.json()
    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["retry-after"] == "5"
    assert body["code"] == "health.not_ready"
    assert body["checks"] == {"database": "ok", "redis": "unavailable"}
    assert "127.0.0.1" not in response.text


async def test_liveness_survives_dependency_outage(redis_down: httpx.AsyncClient) -> None:
    assert (await redis_down.get("/health/live")).status_code == 200


async def test_openapi_documents_health_probes(healthy: httpx.AsyncClient) -> None:
    schema = (await healthy.get("/api/v1/openapi.json")).json()
    assert schema["paths"]["/health/ready"]["get"]["operationId"] == "health_ready"
