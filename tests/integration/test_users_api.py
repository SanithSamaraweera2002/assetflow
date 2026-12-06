"""User endpoints: validation, keyset pagination, ownership, optimistic concurrency, isolation."""

from collections.abc import Callable
from uuid import uuid4

import httpx
import pytest

from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    create_user,
    login,
    make_tenant,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "users")


async def test_create_user_returns_location_and_etag(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    response = await create_user(client, token, f"new@{tenant.slug}.example.com", "technician")
    body = response.json()
    assert response.status_code == 201
    assert response.headers["location"] == f"/api/v1/users/{body['id']}"
    assert response.headers["etag"] == '"v1"'
    assert body["role"] == "technician"
    assert "password" not in body
    assert "password_hash" not in response.text


async def test_duplicate_email_conflicts_case_insensitively(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    email = f"dup@{tenant.slug}.example.com"
    assert (await create_user(client, token, email)).status_code == 201
    again = await create_user(client, token, email.upper())
    assert again.status_code == 409
    assert again.json()["code"] == "user.email_taken"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "a@b.co", "password": "short", "display_name": "X", "role": "requester"},
        {
            "email": "a@b.co",
            "password": "long enough password",
            "display_name": "",
            "role": "requester",
        },
        {
            "email": "a@b.co",
            "password": "long enough password",
            "display_name": "X",
            "role": "root",
        },
        {
            "email": "a@b.co",
            "password": "long enough password",
            "display_name": "X",
            "role": "admin",
            "is_active": False,
        },
        {"email": "a@b.co", "password": "x" * 200, "display_name": "X", "role": "requester"},
    ],
)
async def test_create_user_validation(
    client: httpx.AsyncClient, tenant: TenantFixture, payload: dict[str, object]
) -> None:
    token = await admin_token(client, tenant)
    response = await client.post("/api/v1/users", headers=bearer(token), json=payload)
    assert response.status_code == 422
    assert response.json()["code"] == "request.validation_failed"


async def test_keyset_pagination_walks_every_user_exactly_once(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    for i in range(6):
        assert (
            await create_user(client, token, f"u{i}@{tenant.slug}.example.com")
        ).status_code == 201

    async def walk(sort: str) -> list[str]:
        seen: list[str] = []
        cursor: str | None = None
        for _ in range(10):
            params: dict[str, str | int] = {"limit": 2, "sort": sort}
            if cursor:
                params["cursor"] = cursor
            page = (await client.get("/api/v1/users", headers=bearer(token), params=params)).json()
            assert len(page["items"]) <= 2
            seen += [u["id"] for u in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                return seen
        raise AssertionError("pagination did not terminate")

    ascending = await walk("created_at")
    descending = await walk("-created_at")
    assert len(ascending) == len(set(ascending)) == 7  # admin + 6
    assert descending == ascending[::-1]


async def test_cursor_tampering_and_cross_query_reuse_are_rejected(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    for i in range(3):
        await create_user(client, token, f"c{i}@{tenant.slug}.example.com", "technician")
    page = (await client.get("/api/v1/users", headers=bearer(token), params={"limit": 1})).json()
    cursor = page["next_cursor"]
    assert cursor

    tampered = cursor[:-2] + ("AA" if not cursor.endswith("AA") else "BB")
    bad = await client.get(
        "/api/v1/users", headers=bearer(token), params={"limit": 1, "cursor": tampered}
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == "request.invalid_cursor"

    other_filter = await client.get(
        "/api/v1/users",
        headers=bearer(token),
        params={"limit": 1, "cursor": cursor, "role": "technician"},
    )
    assert other_filter.status_code == 400


async def test_list_filters_and_unknown_parameters(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    await create_user(client, token, f"t@{tenant.slug}.example.com", "technician")
    techs = (
        await client.get("/api/v1/users", headers=bearer(token), params={"role": "technician"})
    ).json()["items"]
    assert [u["role"] for u in techs] == ["technician"]
    for params in ({"bogus": "1"}, {"limit": 0}, {"limit": 1000}, {"sort": "email"}):
        response = await client.get("/api/v1/users", headers=bearer(token), params=params)
        assert response.status_code == 422, params


async def test_requester_can_read_self_only_and_cannot_list(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    email = f"req@{tenant.slug}.example.com"
    me = (await create_user(client, token, email)).json()
    req_token = (await login(client, tenant.slug, email)).json()["access_token"]

    assert (
        await client.get(f"/api/v1/users/{me['id']}", headers=bearer(req_token))
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/users/{tenant.admin_id}", headers=bearer(req_token))
    ).status_code == 403
    assert (await client.get("/api/v1/users", headers=bearer(req_token))).status_code == 403


async def test_auditor_is_read_only(client: httpx.AsyncClient, tenant: TenantFixture) -> None:
    token = await admin_token(client, tenant)
    email = f"aud@{tenant.slug}.example.com"
    await create_user(client, token, email, "auditor")
    aud = (await login(client, tenant.slug, email)).json()["access_token"]
    assert (await client.get("/api/v1/users", headers=bearer(aud))).status_code == 200
    assert (await create_user(client, aud, f"x@{tenant.slug}.example.com")).status_code == 403


async def test_update_requires_if_match_and_detects_lost_updates(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    created = await create_user(client, token, f"v@{tenant.slug}.example.com")
    url = f"/api/v1/users/{created.json()['id']}"

    missing = await client.patch(url, headers=bearer(token), json={"display_name": "A"})
    assert missing.status_code == 428
    malformed = await client.patch(
        url, headers={**bearer(token), "If-Match": "abc"}, json={"display_name": "A"}
    )
    assert malformed.status_code == 400

    first = await client.patch(
        url, headers={**bearer(token), "If-Match": '"v1"'}, json={"display_name": "Alice"}
    )
    assert first.status_code == 200
    assert first.json()["version"] == 2
    assert first.headers["etag"] == '"v2"'

    stale = await client.patch(
        url, headers={**bearer(token), "If-Match": '"v1"'}, json={"display_name": "Bob"}
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "resource.stale_version"
    assert (await client.get(url, headers=bearer(token))).json()["display_name"] == "Alice"


async def test_empty_patch_is_rejected(client: httpx.AsyncClient, tenant: TenantFixture) -> None:
    token = await admin_token(client, tenant)
    response = await client.patch(
        f"/api/v1/users/{tenant.admin_id}", headers={**bearer(token), "If-Match": '"v1"'}, json={}
    )
    assert response.status_code == 422


async def test_unknown_user_is_404_and_other_tenants_users_are_invisible(
    client: httpx.AsyncClient,
    integration_settings: Callable[..., Settings],
    tenant: TenantFixture,
) -> None:
    other = await make_tenant(integration_settings(), "foreign")
    token = await admin_token(client, tenant)
    for user_id in (uuid4(), other.admin_id):
        got = await client.get(f"/api/v1/users/{user_id}", headers=bearer(token))
        assert got.status_code == 404
        patched = await client.patch(
            f"/api/v1/users/{user_id}",
            headers={**bearer(token), "If-Match": '"v1"'},
            json={"display_name": "pwned"},
        )
        assert patched.status_code == 404
    listing = (await client.get("/api/v1/users", headers=bearer(token))).json()["items"]
    assert str(other.admin_id) not in {u["id"] for u in listing}
