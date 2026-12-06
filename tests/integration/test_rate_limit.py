"""Redis sliding-window limiter: atomicity, window rollover, and the endpoints that use it."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime

import httpx
import pytest
from redis.asyncio import Redis

from assetflow.modules.identity.api import TokenService
from assetflow.platform.config import Settings
from assetflow.platform.principal import Role
from assetflow.platform.ratelimit import RateLimiter, RateLimiterUnavailableError
from tests.conftest import TEST_PEM
from tests.integration.helpers import admin_token, bearer, login, make_tenant

pytestmark = pytest.mark.integration
ClientFactory = Callable[..., AsyncIterator[httpx.AsyncClient]]


@pytest.fixture
async def limiter(redis_url: str) -> AsyncIterator[RateLimiter]:
    redis = Redis.from_url(redis_url, decode_responses=True)
    yield RateLimiter(redis, prefix=f"test:{uuid.uuid4().hex}")
    await redis.aclose()


async def test_allows_up_to_the_limit_then_rejects_with_retry_after(limiter: RateLimiter) -> None:
    results = [await limiter.hit("k", limit=3, window_s=60) for _ in range(5)]
    assert [r.allowed for r in results] == [True, True, True, False, False]
    assert [r.remaining for r in results[:3]] == [2, 1, 0]
    assert 1 <= results[3].reset_s <= 60


async def test_keys_are_independent(limiter: RateLimiter) -> None:
    assert (await limiter.hit("a", limit=1, window_s=60)).allowed
    assert not (await limiter.hit("a", limit=1, window_s=60)).allowed
    assert (await limiter.hit("b", limit=1, window_s=60)).allowed


async def test_concurrent_hits_never_exceed_the_limit(limiter: RateLimiter) -> None:
    results = await asyncio.gather(*(limiter.hit("race", limit=10, window_s=60) for _ in range(60)))
    assert sum(r.allowed for r in results) == 10


async def test_capacity_returns_after_the_window_passes(limiter: RateLimiter) -> None:
    assert (await limiter.hit("w", limit=1, window_s=1)).allowed
    assert not (await limiter.hit("w", limit=1, window_s=1)).allowed
    await asyncio.sleep(2.2)  # two full windows: previous-window weight has decayed to zero
    assert (await limiter.hit("w", limit=1, window_s=1)).allowed


async def test_unavailable_redis_raises_a_typed_error() -> None:
    dead = RateLimiter(Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.5))
    with pytest.raises(RateLimiterUnavailableError):
        await dead.hit("k", limit=1, window_s=1)


async def test_login_is_throttled_per_identity_even_with_the_right_password(
    integration_settings: Callable[..., Settings], client_factory: ClientFactory
) -> None:
    settings = integration_settings(login_identity_limit_per_min=3)
    tenant = await make_tenant(settings, "rl-id")
    async for client in client_factory(settings, "198.51.100.10"):
        for _ in range(3):
            bad = await login(client, tenant.slug, tenant.admin_email, "wrong password here")
            assert bad.status_code == 401
        blocked = await login(client, tenant.slug, tenant.admin_email)  # correct password
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "rate_limit.exceeded"
        assert int(blocked.headers["retry-after"]) >= 1


async def test_login_is_throttled_per_ip_across_identities(
    integration_settings: Callable[..., Settings], client_factory: ClientFactory
) -> None:
    settings = integration_settings(login_ip_limit_per_min=2)
    async for client in client_factory(settings, "198.51.100.20"):
        codes = [
            (await login(client, "nope-tenant", f"user{i}@example.com", "whatever")).status_code
            for i in range(4)
        ]
    assert codes == [401, 401, 429, 429]


async def test_authenticated_requests_carry_rate_limit_headers_and_are_capped(
    integration_settings: Callable[..., Settings], client_factory: ClientFactory
) -> None:
    settings = integration_settings(user_limit_per_min=3)
    tenant = await make_tenant(settings, "rl-user")
    async for client in client_factory(settings, "198.51.100.30"):
        token = await admin_token(client, tenant)
        statuses = []
        for _ in range(5):
            response = await client.get("/api/v1/me", headers=bearer(token))
            statuses.append(response.status_code)
        assert statuses == [200, 200, 200, 429, 429]
        assert response.headers["retry-after"]
        assert response.headers["ratelimit-limit"] == "3"


async def test_auth_routes_fail_closed_but_reads_fail_open_when_redis_is_down(
    integration_settings: Callable[..., Settings], client_factory: ClientFactory
) -> None:
    settings = integration_settings(redis_url="redis://127.0.0.1:1/0")
    tenant = await make_tenant(integration_settings(), "rl-down")
    tokens = TokenService(
        private_key_pem=TEST_PEM,
        active_kid="test-1",
        retiring_public_keys_pem={},
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        ttl_s=600,
        clock=lambda: datetime.now(UTC),
    )
    token = tokens.issue(
        user_id=tenant.admin_id, tenant_id=tenant.tenant_id, role=Role.ADMIN, token_version=1
    )
    async for client in client_factory(settings, "198.51.100.40"):
        closed = await login(client, tenant.slug, tenant.admin_email)
        assert closed.status_code == 503
        assert closed.json()["code"] == "rate_limit.unavailable"
        opened = await client.get("/api/v1/me", headers=bearer(token))
        assert opened.status_code == 200
