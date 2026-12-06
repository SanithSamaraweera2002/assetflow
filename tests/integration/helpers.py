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
