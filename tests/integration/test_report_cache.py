"""Report cache: hits, read-your-writes, tenant isolation, single flight, and failing safe."""

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from assetflow.container import Container
from assetflow.platform.config import Settings
from assetflow.platform.metrics import METRICS
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    create_asset,
    make_tenant,
    transition,
    user_token,
)

pytestmark = pytest.mark.integration


def outcome(name: str) -> float:
    return METRICS.registry.get_sample_value("af_report_cache_total", {"outcome": name}) or 0.0


def container_of(client: httpx.AsyncClient) -> Container:
    transport: Any = client._transport
    container: Container = transport.app.state.container
    return container


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "rcache")


async def counts(client: httpx.AsyncClient, token: str) -> httpx.Response:
    return await client.get("/api/v1/reports/asset-state-counts", headers=bearer(token))


async def add_stocked_asset(client: httpx.AsyncClient, token: str) -> None:
    asset = (await create_asset(client, token)).json()
    assert (await transition(client, token, asset, "in_stock")).status_code == 200


async def test_second_read_is_served_from_the_cache(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    await add_stocked_asset(client, admin)
    hits, misses = outcome("hit"), outcome("miss")
    first = await counts(client, admin)
    second = await counts(client, admin)
    assert first.status_code == second.status_code == 200
    assert first.content == second.content and first.headers["etag"] == second.headers["etag"]
    assert outcome("miss") - misses == 1 and outcome("hit") - hits == 1
    assert first.headers["cache-control"] == "private, max-age=30"
    revalidated = await client.get(
        "/api/v1/reports/asset-state-counts",
        headers={**bearer(admin), "If-None-Match": first.headers["etag"]},
    )
    assert revalidated.status_code == 304


async def test_a_write_is_visible_to_the_very_next_read(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    await add_stocked_asset(client, admin)
    before = {(c["type"], c["state"]): c["count"] for c in (await counts(client, admin)).json()}
    await counts(client, admin)  # now cached
    await add_stocked_asset(client, admin)
    after = {(c["type"], c["state"]): c["count"] for c in (await counts(client, admin)).json()}
    assert after[("laptop", "in_stock")] == before[("laptop", "in_stock")] + 1


async def test_rejected_writes_do_not_throw_the_cache_away(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    await counts(client, admin)
    redis = container_of(client).resources.redis
    key = f"af:{tenant.tenant_id}:rpt:epoch"
    epoch = await redis.get(key)
    bad = await client.post("/api/v1/assets", headers=bearer(admin), json={"type": "nonsense"})
    assert bad.status_code == 422
    assert await redis.get(key) == epoch
    hits = outcome("hit")
    await counts(client, admin)
    assert outcome("hit") - hits == 1


async def test_tenants_never_share_cache_entries(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
) -> None:
    other = await make_tenant(integration_settings(), "rcache-other")
    mine, theirs = await admin_token(client, tenant), await admin_token(client, other)
    await add_stocked_asset(client, mine)
    assert (await counts(client, mine)).json() != []
    await counts(client, mine)  # cached for the first tenant
    assert (await counts(client, theirs)).json() == []  # the second tenant must not see it
    redis = container_of(client).resources.redis
    mine_keys = {k async for k in redis.scan_iter(f"af:{tenant.tenant_id}:rpt:*")}
    their_keys = {k async for k in redis.scan_iter(f"af:{other.tenant_id}:rpt:*")}
    assert mine_keys and their_keys and not mine_keys & their_keys


async def test_permissions_are_checked_before_the_cache(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    tech, _ = await user_token(client, admin, tenant, "technician")
    path = "/api/v1/reports/depreciation"
    assert (await client.get(path, headers=bearer(admin))).status_code == 200  # fills the cache
    assert (await client.get(path, headers=bearer(admin))).status_code == 200
    assert (await client.get(path, headers=bearer(tech))).status_code == 403
    assert (await client.get(path)).status_code == 401


async def test_concurrent_cold_reads_compute_once(
    client: httpx.AsyncClient, tenant: TenantFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await admin_token(client, tenant)
    reports = container_of(client).reports
    real = reports.sla
    calls = 0

    async def slow(tenant_id: Any) -> Any:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.3)
        return await real(tenant_id)

    monkeypatch.setattr(reports, "sla", slow)
    results = await asyncio.gather(
        *(client.get("/api/v1/reports/sla", headers=bearer(admin)) for _ in range(15))
    )
    assert {r.status_code for r in results} == {200}
    assert len({r.content for r in results}) == 1
    assert calls == 1


async def test_bump_invalidates_everything_for_that_tenant_only(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
) -> None:
    other = await make_tenant(integration_settings(), "rcache-bump")
    mine, theirs = await admin_token(client, tenant), await admin_token(client, other)
    await counts(client, mine)
    await counts(client, theirs)
    await container_of(client).report_cache.bump(tenant.tenant_id)  # what the worker does
    hits, misses = outcome("hit"), outcome("miss")
    await counts(client, mine)
    assert outcome("miss") - misses == 1
    await counts(client, theirs)
    assert outcome("hit") - hits == 1


async def test_redis_failure_falls_back_to_the_database(
    client: httpx.AsyncClient, tenant: TenantFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = await admin_token(client, tenant)
    await add_stocked_asset(client, admin)
    cache = container_of(client).report_cache

    class Broken:
        def __getattr__(self, name: str) -> Any:
            async def fail(*_: Any, **__: Any) -> Any:
                raise RedisConnectionError("redis is down")

            return fail

    monkeypatch.setattr(cache, "_redis", Broken())
    errors = outcome("error")
    response = await counts(client, admin)
    assert response.status_code == 200 and response.json() != []
    assert outcome("error") - errors >= 1
    await cache.bump(tenant.tenant_id)  # must not raise either


async def test_a_ttl_of_zero_turns_the_cache_off(
    integration_settings: Callable[..., Settings],
    client_factory: Callable[..., AsyncIterator[httpx.AsyncClient]],
    tenant: TenantFixture,
) -> None:
    async for c in client_factory(integration_settings(report_cache_ttl_s=0)):
        admin = await admin_token(c, tenant)
        bypass, hits = outcome("bypass"), outcome("hit")
        assert (await counts(c, admin)).status_code == 200
        assert (await counts(c, admin)).status_code == 200
        assert outcome("bypass") - bypass == 2 and outcome("hit") == hits
