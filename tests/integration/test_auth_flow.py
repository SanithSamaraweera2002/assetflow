"""Login, refresh rotation, reuse detection (token theft), logout, revocation."""

from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from assetflow.platform.config import Settings
from tests.integration.helpers import (
    CSRF,
    TenantFixture,
    admin_token,
    bearer,
    create_user,
    login,
    make_tenant,
)

pytestmark = pytest.mark.integration
ClientFactory = Callable[..., AsyncIterator[httpx.AsyncClient]]
COOKIE = "af_refresh"


def refresh_cookie(response: httpx.Response) -> str:
    value = response.cookies.get(COOKIE)
    assert value, "no refresh cookie in response"
    return value


async def refresh_with(
    client: httpx.AsyncClient, token: str, extra: dict[str, str] | None = None
) -> httpx.Response:
    headers = {**CSRF, "Cookie": f"{COOKIE}={token}", **(extra or {})}
    return await client.post("/api/v1/auth/refresh", headers=headers)


@pytest.fixture
async def tenant(
    integration_settings: Callable[..., Settings],
) -> TenantFixture:
    return await make_tenant(integration_settings())


async def test_login_success_sets_hardened_cookie_and_returns_access_token(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    response = await login(client, tenant.slug, tenant.admin_email)
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "Bearer"
    assert body["user"]["role"] == "admin"
    assert "password" not in response.text
    assert response.headers["cache-control"] == "no-store"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/api/v1/auth" in cookie
    assert "secure" not in cookie.replace("samesite", "")  # cookie_secure=False in this fixture


async def test_cookie_is_secure_when_configured(
    integration_settings: Callable[..., Settings],
    client_factory: ClientFactory,
    tenant: TenantFixture,
) -> None:
    async for secure_client in client_factory(integration_settings(cookie_secure=True)):
        response = await login(secure_client, tenant.slug, tenant.admin_email)
        assert "secure" in response.headers["set-cookie"].lower().replace("samesite", "")


async def test_failed_logins_are_indistinguishable(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    wrong_password = await login(client, tenant.slug, tenant.admin_email, "wrong password here")
    unknown_user = await login(client, tenant.slug, "nobody@example.com")
    unknown_tenant = await login(client, "no-such-tenant", tenant.admin_email)
    shapes = {
        (r.status_code, r.json()["code"], r.json()["title"], r.headers["www-authenticate"])
        for r in (wrong_password, unknown_user, unknown_tenant)
    }
    assert len(shapes) == 1
    assert shapes.pop()[:2] == (401, "auth.invalid_credentials")
    assert COOKIE not in wrong_password.headers.get("set-cookie", "")


async def test_malformed_login_bodies_are_rejected(client: httpx.AsyncClient) -> None:
    for body in (
        {},
        {"tenant": "x", "email": "a@b.co", "password": "p"},
        {"tenant": "valid-tenant", "email": "not-an-email", "password": "p"},
        {"tenant": "valid-tenant", "email": "a@b.co", "password": "p" * 500},
        {"tenant": "valid-tenant", "email": "a@b.co", "password": "p", "extra": 1},
    ):
        assert (await client.post("/api/v1/auth/login", json=body)).status_code == 422


async def test_access_token_authenticates_me(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    me = await client.get("/api/v1/me", headers=bearer(token))
    assert me.status_code == 200
    assert me.json()["email"] == tenant.admin_email


async def test_missing_or_invalid_bearer_is_401(client: httpx.AsyncClient) -> None:
    for headers in ({}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Basic abc"}):
        response = await client.get("/api/v1/me", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Bearer")


async def test_refresh_rotates_the_token_and_returns_a_new_access_token(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    first = await login(client, tenant.slug, tenant.admin_email)
    old_cookie = refresh_cookie(first)
    rotated = await refresh_with(client, old_cookie)
    assert rotated.status_code == 200
    new_cookie = refresh_cookie(rotated)
    assert new_cookie != old_cookie
    me = await client.get("/api/v1/me", headers=bearer(rotated.json()["access_token"]))
    assert me.status_code == 200


async def test_token_theft_replay_after_rotation_revokes_the_whole_family(
    integration_settings: Callable[..., Settings],
    client_factory: ClientFactory,
    tenant: TenantFixture,
) -> None:
    """Attacker and victim share one refresh token; the second use must burn the session."""
    async for client in client_factory(integration_settings(refresh_reuse_grace_s=0)):
        stolen = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))

        victim = await refresh_with(client, stolen)  # legitimate rotation
        assert victim.status_code == 200
        victim_cookie = refresh_cookie(victim)

        attacker = await refresh_with(client, stolen)  # replay of the rotated token
        assert attacker.status_code == 401
        assert attacker.json()["code"] == "auth.token_reuse_detected"

        # The victim's newest token is dead too: the family was revoked.
        after = await refresh_with(client, victim_cookie)
        assert after.status_code == 401
        assert after.json()["code"] == "auth.invalid_token"


async def test_reuse_inside_grace_window_is_a_retry_not_theft(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    first = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))
    winner = await refresh_with(client, first)
    assert winner.status_code == 200
    retry = await refresh_with(client, first)  # double-submit from a flaky network
    assert retry.status_code == 409
    assert retry.json()["code"] == "auth.refresh_in_progress"
    assert (await refresh_with(client, refresh_cookie(winner))).status_code == 200  # still alive


async def test_logout_revokes_the_session(client: httpx.AsyncClient, tenant: TenantFixture) -> None:
    cookie = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))
    out = await client.post("/api/v1/auth/logout", headers={**CSRF, "Cookie": f"{COOKIE}={cookie}"})
    assert out.status_code == 204
    assert (await refresh_with(client, cookie)).status_code == 401


async def test_refresh_requires_csrf_header_and_trusted_origin(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    cookie = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))
    no_header = await client.post("/api/v1/auth/refresh", headers={"Cookie": f"{COOKIE}={cookie}"})
    assert no_header.status_code == 403
    evil = await refresh_with(client, cookie, {"Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert evil.json()["code"] == "auth.csrf_failed"
    good = await refresh_with(client, cookie, {"Origin": "http://localhost:5173"})
    assert good.status_code == 200  # the rejected attempts did not consume the token


async def test_refresh_accepts_the_origin_the_page_was_served_from(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    cookie = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))
    same_origin = await refresh_with(client, cookie, {"Origin": "http://test"})  # Host is "test"
    assert same_origin.status_code == 200


async def test_refresh_without_cookie_is_401(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/v1/auth/refresh", headers=CSRF)
    assert response.status_code == 401


async def test_expired_refresh_token_is_rejected(
    client: httpx.AsyncClient, integration_settings: Callable[..., Settings], tenant: TenantFixture
) -> None:
    cookie = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))
    settings = integration_settings()
    assert settings.migration_database_url is not None
    engine = create_async_engine(settings.migration_database_url.get_secret_value())
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE refresh_tokens SET expires_at = now() - interval '1 minute' "
                "WHERE tenant_id = :t"
            ),
            {"t": str(tenant.tenant_id)},
        )
    await engine.dispose()
    assert (await refresh_with(client, cookie)).status_code == 401


async def test_refresh_token_cannot_be_replayed_against_another_tenant(
    client: httpx.AsyncClient, integration_settings: Callable[..., Settings], tenant: TenantFixture
) -> None:
    other = await make_tenant(integration_settings(), "other")
    cookie = refresh_cookie(await login(client, tenant.slug, tenant.admin_email))
    _, secret = cookie.split(".", 1)
    swapped = f"{other.tenant_id}.{secret}"
    assert (await refresh_with(client, swapped)).status_code == 401
    assert (await refresh_with(client, cookie)).status_code == 200  # original untouched


async def test_deactivating_a_user_ends_their_sessions(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    created = await create_user(client, token, f"victim@{tenant.slug}.example.com")
    user_id, etag = created.json()["id"], created.headers["etag"]
    victim_login = await login(client, tenant.slug, f"victim@{tenant.slug}.example.com")
    victim_cookie = refresh_cookie(victim_login)

    patched = await client.patch(
        f"/api/v1/users/{user_id}",
        headers={**bearer(token), "If-Match": etag},
        json={"is_active": False},
    )
    assert patched.status_code == 200
    assert (await refresh_with(client, victim_cookie)).status_code == 401
    assert (
        await login(client, tenant.slug, f"victim@{tenant.slug}.example.com")
    ).status_code == 401


async def test_demoted_admin_loses_privileged_access_immediately(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    second = await create_user(client, token, f"second@{tenant.slug}.example.com", role="admin")
    second_token = (await login(client, tenant.slug, f"second@{tenant.slug}.example.com")).json()[
        "access_token"
    ]
    assert (
        await create_user(client, second_token, f"a1@{tenant.slug}.example.com")
    ).status_code == 201

    demote = await client.patch(
        f"/api/v1/users/{second.json()['id']}",
        headers={**bearer(token), "If-Match": second.headers["etag"]},
        json={"role": "requester"},
    )
    assert demote.status_code == 200
    # Same, still-unexpired access token: the privileged check sees the bumped token_version.
    stale = await create_user(client, second_token, f"a2@{tenant.slug}.example.com")
    assert stale.status_code == 401
