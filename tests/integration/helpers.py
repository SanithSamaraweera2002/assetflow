"""Test helpers: tenant provisioning and login through the real API."""

import uuid
from dataclasses import dataclass
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import create_async_engine

from assetflow.modules.identity.api import PasswordService, provision_tenant
from assetflow.platform.config import Settings

PASSWORD = "correct horse battery staple"
CSRF = {"X-AF-CSRF": "1"}


@dataclass(frozen=True, slots=True)
class TenantFixture:
    slug: str
    tenant_id: UUID
    admin_id: UUID
    admin_email: str


def passwords_for(settings: Settings) -> PasswordService:
    return PasswordService(
        time_cost=settings.argon2_time_cost,
        memory_kib=settings.argon2_memory_kib,
        parallelism=settings.argon2_parallelism,
        concurrency=2,
    )


async def make_tenant(settings: Settings, label: str = "t") -> TenantFixture:
    suffix = uuid.uuid4().hex[:10]
    slug = f"{label}-{suffix}"
    assert settings.migration_database_url is not None
    engine = create_async_engine(settings.migration_database_url.get_secret_value())
    try:
        tenant_id, admin_id = await provision_tenant(
            engine,
            passwords_for(settings),
            slug=slug,
            name=f"Tenant {suffix}",
            admin_email=f"admin@{slug}.example.com",
            admin_password=PASSWORD,
        )
    finally:
        await engine.dispose()
    return TenantFixture(slug, tenant_id, admin_id, f"admin@{slug}.example.com")


async def login(
    client: httpx.AsyncClient, tenant: str, email: str, password: str = PASSWORD
) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/login", json={"tenant": tenant, "email": email, "password": password}
    )


async def admin_token(client: httpx.AsyncClient, tenant: TenantFixture) -> str:
    response = await login(client, tenant.slug, tenant.admin_email)
    assert response.status_code == 200, response.text
    token: str = response.json()["access_token"]
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def create_user(
    client: httpx.AsyncClient,
    token: str,
    email: str,
    role: str = "requester",
    password: str = PASSWORD,
) -> httpx.Response:
    return await client.post(
        "/api/v1/users",
        headers=bearer(token),
        json={"email": email, "password": password, "display_name": "Test User", "role": role},
    )


def if_match(version: int) -> dict[str, str]:
    return {"If-Match": f'"v{version}"'}


def asset_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "type": "laptop",
        "tag": f"LT-{uuid.uuid4().hex[:8]}",
        "name": "ThinkPad T14",
        "serial": f"SN-{uuid.uuid4().hex[:10]}",
        "purchase_date": "2026-01-15",
        "purchase_cost": "1200.00",
        "salvage_value": "100.00",
        "useful_life_months": 36,
        "warranty_end": "2029-01-15",
    }
    payload.update(overrides)
    return payload


async def create_asset(
    client: httpx.AsyncClient, token: str, **overrides: object
) -> httpx.Response:
    return await client.post(
        "/api/v1/assets", headers=bearer(token), json=asset_payload(**overrides)
    )


async def transition(
    client: httpx.AsyncClient, token: str, asset: dict[str, object], to_state: str
) -> httpx.Response:
    return await client.post(
        f"/api/v1/assets/{asset['id']}/transitions",
        headers={**bearer(token), **if_match(int(str(asset["version"])))},
        json={"to_state": to_state},
    )


async def user_token(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture, role: str
) -> tuple[str, str]:
    """Create a user with the role and return (access token, user id)."""
    email = f"{role}-{uuid.uuid4().hex[:6]}@{tenant.slug}.example.com"
    created = await create_user(client, admin, email, role)
    assert created.status_code == 201, created.text
    logged_in = await login(client, tenant.slug, email)
    return logged_in.json()["access_token"], created.json()["id"]
