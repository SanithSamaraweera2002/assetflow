from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from assetflow.platform.config import Settings

pytestmark = pytest.mark.integration

ClientFactory = Callable[..., AsyncIterator[httpx.AsyncClient]]


async def test_live(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["cache-control"] == "no-store"


async def test_ready_with_real_postgres_redis_and_current_schema(client: httpx.AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "redis": "ok", "migrations": "ok"},
    }


async def test_ready_reports_unavailable_dependency_without_leaking_errors(
    integration_settings: Callable[..., Settings], client_factory: ClientFactory
) -> None:
    settings = integration_settings(redis_url="redis://127.0.0.1:1/0")
    async for client in client_factory(settings):
        response = await client.get("/health/ready")
        body = response.json()
        assert response.status_code == 503
        assert response.headers["content-type"] == "application/problem+json"
        assert response.headers["retry-after"] == "5"
        assert body["code"] == "health.not_ready"
        assert body["checks"]["redis"] == "unavailable"
        assert body["checks"]["database"] == "ok"
        assert "127.0.0.1" not in response.text
        assert (await client.get("/health/live")).status_code == 200


async def test_openapi_documents_health_probes(client: httpx.AsyncClient) -> None:
    schema = (await client.get("/api/v1/openapi.json")).json()
    assert schema["paths"]["/health/ready"]["get"]["operationId"] == "health_ready"
