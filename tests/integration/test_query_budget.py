"""Query budgets: a request's SQL statement count must not grow with the amount of data (no N+1)."""

from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import event

from assetflow.main import create_app
from assetflow.platform.config import Settings
from tests.integration.helpers import (
    admin_token,
    asset_payload,
    bearer,
    create_asset,
    make_tenant,
    transition,
)

pytestmark = pytest.mark.integration


class Counter:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def __call__(self, *args: object) -> None:
        self.statements.append(str(args[2]))


@pytest.fixture
async def counted_client(
    integration_settings: Callable[..., Settings],
) -> AsyncIterator[tuple[httpx.AsyncClient, Counter]]:
    app = create_app(integration_settings())
    counter = Counter()
    async with LifespanManager(app):
        engine = app.state.resources.engine.sync_engine
        event.listen(engine, "before_cursor_execute", counter)
        transport = httpx.ASGITransport(app=app, client=("203.0.113.7", 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, counter
        event.remove(engine, "before_cursor_execute", counter)


async def statements_for(client: httpx.AsyncClient, counter: Counter, path: str, token: str) -> int:
    counter.statements.clear()
    response = await client.get(path, headers=bearer(token))
    assert response.status_code == 200, response.text
    return len(counter.statements)


async def test_listing_and_reading_assets_use_a_constant_number_of_statements(
    counted_client: tuple[httpx.AsyncClient, Counter],
    integration_settings: Callable[..., Settings],
) -> None:
    client, counter = counted_client
    tenant = await make_tenant(integration_settings(), "budget")
    token = await admin_token(client, tenant)
    first = (await create_asset(client, token)).json()
    small = await statements_for(client, counter, "/api/v1/assets?limit=50", token)
    for _ in range(40):
        await client.post("/api/v1/assets", headers=bearer(token), json=asset_payload())
    await transition(client, token, first, "in_stock")
    big = await statements_for(client, counter, "/api/v1/assets?limit=50", token)
    assert small == big == 2  # set tenant + one joined query, whatever the page size
    one = await statements_for(client, counter, f"/api/v1/assets/{first['id']}", token)
    assert one <= 3
    history = await statements_for(client, counter, f"/api/v1/assets/{first['id']}/history", token)
    assert history <= 3
    mine = await statements_for(client, counter, "/api/v1/me/assets", token)
    assert mine <= 2
    audit = await statements_for(client, counter, "/api/v1/audit?limit=100", token)
    assert audit <= 2
