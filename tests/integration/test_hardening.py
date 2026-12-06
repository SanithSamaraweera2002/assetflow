"""Abuse cases from the threat model: hostile input, and retention of expired rows."""

from collections.abc import AsyncIterator, Callable
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow import worker
from assetflow.container import build_container
from assetflow.platform.config import Settings
from assetflow.platform.resources import build_resources, close_resources
from tests.integration.helpers import TenantFixture, admin_token, bearer, make_tenant
from tests.integration.test_tickets_api import open_ticket

pytestmark = pytest.mark.integration

INJECTIONS = ["' OR 1=1 --", "'; DROP TABLE tickets; --", "' UNION SELECT * FROM users --", "%00"]


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "hard")


async def test_extremely_nested_json_is_a_clean_400_not_a_crash(client: httpx.AsyncClient) -> None:
    body = "[" * 100_000 + "]" * 100_000
    response = await client.post(
        "/api/v1/auth/login", content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code in (400, 413, 422)
    assert (await client.get("/health/live")).status_code == 200


@pytest.mark.parametrize("payload", INJECTIONS)
async def test_sql_metacharacters_are_data_everywhere(
    client: httpx.AsyncClient, tenant: TenantFixture, payload: str
) -> None:
    token = await admin_token(client, tenant)
    for key in ("resource_type", "resource_id"):
        found = await client.get("/api/v1/audit", params={key: payload}, headers=bearer(token))
        assert found.status_code == 200
        assert found.json()["items"] == []
    ticket = await open_ticket(client, token, title=payload[:200], description=payload)
    stored = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(token))
    assert stored.json()["description"] == payload  # stored and returned verbatim, never executed
    login = await client.post(
        "/api/v1/auth/login", json={"tenant": payload, "email": payload, "password": payload}
    )
    assert login.status_code in (401, 422)
    assert (await client.get("/api/v1/tickets", headers=bearer(token))).status_code == 200


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


async def test_purge_removes_only_expired_rows_and_whole_token_families(
    integration_settings: Callable[..., Settings], tenant: TenantFixture, owner: AsyncEngine
) -> None:
    settings = integration_settings()
    resources = build_resources(settings)
    worker._container = build_container(settings, resources)
    old, fresh = uuid4(), uuid4()
    dead_family, live_family = uuid4(), uuid4()
    parent, child_live = uuid4(), uuid4()
    try:
        async with owner.begin() as conn:
            for family, token_id, parent_id, expires in (
                (dead_family, uuid4(), None, "now() - interval '5 days'"),
                (live_family, parent, None, "now() - interval '5 days'"),
                (live_family, child_live, parent, "now() + interval '5 days'"),
            ):
                await conn.execute(
                    text(
                        "INSERT INTO refresh_tokens (id, tenant_id, user_id, family_id, parent_id, "
                        f"token_hash, issued_at, expires_at) VALUES (:i, :t, :u, :f, :p, :h, now(), {expires})"
                    ),
                    {
                        "i": token_id,
                        "t": tenant.tenant_id,
                        "u": tenant.admin_id,
                        "f": family,
                        "p": parent_id,
                        "h": uuid4().bytes,
                    },
                )
            for key, age in ((old, "30 hours"), (fresh, "1 hour")):
                await conn.execute(
                    text(
                        "INSERT INTO idempotency_keys (tenant_id, actor_id, key, request_hash, "
                        "response_code, response_body, created_at) VALUES (:t, :a, :k, :h, 200, "
                        f"'{{}}', now() - interval '{age}')"
                    ),
                    {"t": tenant.tenant_id, "a": tenant.admin_id, "k": key, "h": b"x"},
                )
        purged = await worker.purge_once()
        assert purged >= 2
        async with owner.connect() as conn:
            families = {
                r[0]
                for r in await conn.execute(
                    text("SELECT family_id FROM refresh_tokens WHERE tenant_id = :t"),
                    {"t": tenant.tenant_id},
                )
            }
            keys = {
                r[0]
                for r in await conn.execute(
                    text("SELECT key FROM idempotency_keys WHERE tenant_id = :t"),
                    {"t": tenant.tenant_id},
                )
            }
        assert dead_family not in families
        assert live_family in families  # an expired parent stays while its child is alive
        assert old not in keys
        assert fresh in keys
    finally:
        worker._container = None
        await close_resources(resources)
