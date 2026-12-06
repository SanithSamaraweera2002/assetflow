"""Maintenance records (linked to asset state) and licence seats (DB-enforced capacity)."""

import asyncio
from collections.abc import Callable
from uuid import uuid4

import httpx
import pytest

from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    make_tenant,
    user_token,
)
from tests.integration.test_assets_api import in_stock, new_asset

pytestmark = pytest.mark.integration


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "maint")


async def state_of(client: httpx.AsyncClient, token: str, asset_id: object) -> str:
    response = await client.get(f"/api/v1/assets/{asset_id}", headers=bearer(token))
    return str(response.json()["state"])


async def test_repair_moves_the_asset_and_closing_returns_it(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    asset = await in_stock(client, admin)
    base = f"/api/v1/assets/{asset['id']}/maintenance"
    opened = await client.post(
        base, headers=bearer(admin), json={"kind": "repair", "description": "Cracked screen"}
    )
    assert opened.status_code == 201, opened.text
    record = opened.json()
    assert await state_of(client, admin, asset["id"]) == "in_repair"

    second = await client.post(
        base, headers=bearer(admin), json={"kind": "inspection", "description": "again"}
    )
    assert second.status_code == 409 and second.json()["code"] == "maintenance.already_open"

    closed = await client.post(
        f"{base}/{record['id']}/close",
        headers=bearer(admin),
        json={"outcome": "repaired", "cost": "120.50"},
    )
    assert closed.status_code == 200 and closed.json()["closed_at"] is not None
    assert await state_of(client, admin, asset["id"]) == "in_stock"
    again = await client.post(f"{base}/{record['id']}/close", headers=bearer(admin), json={})
    assert again.status_code == 409 and again.json()["code"] == "maintenance.closed"
    listed = await client.get(base, headers=bearer(admin))
    assert [r["id"] for r in listed.json()] == [record["id"]]


async def test_unrepairable_retires_and_inspection_leaves_state_alone(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    broken = await in_stock(client, admin)
    base = f"/api/v1/assets/{broken['id']}/maintenance"
    record = (
        await client.post(
            base, headers=bearer(admin), json={"kind": "repair", "description": "Dead board"}
        )
    ).json()
    await client.post(
        f"{base}/{record['id']}/close", headers=bearer(admin), json={"outcome": "unrepairable"}
    )
    assert await state_of(client, admin, broken["id"]) == "retired"

    checked = await in_stock(client, admin)
    inspect = await client.post(
        f"/api/v1/assets/{checked['id']}/maintenance",
        headers=bearer(admin),
        json={"kind": "inspection", "description": "Annual check"},
    )
    assert inspect.status_code == 201
    assert await state_of(client, admin, checked["id"]) == "in_stock"


async def test_maintenance_guards(client: httpx.AsyncClient, tenant: TenantFixture) -> None:
    admin = await admin_token(client, tenant)
    licence = await in_stock(client, admin, type="license", license_seats=2, serial=None)
    procured = await new_asset(client, admin)
    for target in (licence, procured):
        refused = await client.post(
            f"/api/v1/assets/{target['id']}/maintenance",
            headers=bearer(admin),
            json={"kind": "repair", "description": "x"},
        )
        assert refused.status_code == 409
    missing = await client.post(
        f"/api/v1/assets/{uuid4()}/maintenance",
        headers=bearer(admin),
        json={"kind": "repair", "description": "x"},
    )
    assert missing.status_code == 404
    invalid = await client.post(
        f"/api/v1/assets/{procured['id']}/maintenance",
        headers=bearer(admin),
        json={"kind": "repair", "description": "   "},
    )
    assert invalid.status_code == 422
    req, _ = await user_token(client, admin, tenant, "requester")
    assert (
        await client.get(f"/api/v1/assets/{procured['id']}/maintenance", headers=bearer(req))
    ).status_code == 403


async def test_seats_enforce_capacity_and_uniqueness(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    licence = await in_stock(client, admin, type="license", license_seats=2, serial=None)
    base = f"/api/v1/assets/{licence['id']}/seats"
    _, u1 = await user_token(client, admin, tenant, "requester")
    _, u2 = await user_token(client, admin, tenant, "requester")
    _, u3 = await user_token(client, admin, tenant, "requester")

    first = await client.post(base, headers=bearer(admin), json={"user_id": u1})
    assert first.status_code == 201 and first.json()["used"] == 1 and first.json()["total"] == 2
    dup = await client.post(base, headers=bearer(admin), json={"user_id": u1})
    assert dup.status_code == 409 and dup.json()["code"] == "license.seat_already_held"
    assert (await client.post(base, headers=bearer(admin), json={"user_id": u2})).status_code == 201
    full = await client.post(base, headers=bearer(admin), json={"user_id": u3})
    assert full.status_code == 409 and full.json()["code"] == "license.no_free_seat"
    ghost = await client.post(base, headers=bearer(admin), json={"user_id": str(uuid4())})
    assert ghost.status_code == 422 and ghost.json()["code"] == "license.invalid_user"

    released = await client.delete(f"{base}/{u1}", headers=bearer(admin))
    assert released.status_code == 200 and released.json()["used"] == 1
    assert (await client.post(base, headers=bearer(admin), json={"user_id": u3})).status_code == 201
    assert (await client.get(base, headers=bearer(admin))).json()["used"] == 2

    laptop = await in_stock(client, admin)
    not_licence = await client.post(
        f"/api/v1/assets/{laptop['id']}/seats", headers=bearer(admin), json={"user_id": u1}
    )
    assert not_licence.status_code == 409 and not_licence.json()["code"] == "asset.not_a_license"


async def test_racing_assignments_never_exceed_the_seat_count(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    licence = await in_stock(client, admin, type="license", license_seats=3, serial=None)
    base = f"/api/v1/assets/{licence['id']}/seats"
    users = [(await user_token(client, admin, tenant, "requester"))[1] for _ in range(8)]

    async def take(user_id: str) -> int:
        return (
            await client.post(base, headers=bearer(admin), json={"user_id": user_id})
        ).status_code

    codes = await asyncio.gather(*(take(u) for u in users))
    assert sorted(codes) == [201] * 3 + [409] * 5
    assert (await client.get(base, headers=bearer(admin))).json()["used"] == 3


async def test_other_tenants_cannot_see_or_use_them(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
) -> None:
    admin = await admin_token(client, tenant)
    licence = await in_stock(client, admin, type="license", license_seats=2, serial=None)
    other = await make_tenant(integration_settings(), "maint-other")
    stranger = await admin_token(client, other)
    for path in ("seats", "maintenance"):
        response = await client.get(
            f"/api/v1/assets/{licence['id']}/{path}", headers=bearer(stranger)
        )
        assert response.status_code == 404
