"""The database is the last line of defence: rules hold for direct SQL, bypassing the service."""

import uuid
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow.modules.assets.api import TRANSITIONS
from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    create_asset,
    if_match,
    make_tenant,
    transition,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def owner(owner_url: str, migrated_db: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def app_engine(app_url: str, migrated_db: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(app_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "dbrules")


async def make_stocked(client: httpx.AsyncClient, tenant: TenantFixture) -> uuid.UUID:
    token = await admin_token(client, tenant)
    created = (await create_asset(client, token)).json()
    moved = await transition(client, token, created, "in_stock")
    assert moved.status_code == 200
    return uuid.UUID(created["id"])


async def test_python_and_database_transition_tables_are_identical(owner: AsyncEngine) -> None:
    async with owner.connect() as conn:
        rows = await conn.execute(
            text("SELECT from_state::text, to_state::text FROM asset_allowed_transitions")
        )
        in_db = {(a, b) for a, b in rows}
    in_python = {(a.value, b.value) for a, targets in TRANSITIONS.items() for b in targets}
    assert in_db == in_python


async def test_direct_sql_cannot_make_an_illegal_state_change(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    asset_id = await make_stocked(client, tenant)
    for target in ("procured", "disposed"):
        with pytest.raises((DBAPIError, IntegrityError), match="illegal asset transition"):
            async with owner.begin() as conn:
                await conn.execute(
                    text("UPDATE assets SET state = :s WHERE id = :id"),
                    {"s": target, "id": asset_id},
                )


async def test_direct_sql_cannot_insert_an_asset_in_a_later_state(
    tenant: TenantFixture, owner: AsyncEngine
) -> None:
    with pytest.raises((DBAPIError, IntegrityError), match="must start as procured"):
        async with owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO assets (tenant_id, type, tag, name, state, purchase_date, "
                    "purchase_cost, useful_life_months) VALUES (:t, 'laptop', 'direct-1', 'n', "
                    "'in_stock', '2026-01-01', 10, 12)"
                ),
                {"t": tenant.tenant_id},
            )


async def test_assigned_state_without_an_open_assignment_cannot_commit(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    asset_id = await make_stocked(client, tenant)
    with pytest.raises((DBAPIError, IntegrityError), match="disagrees with its open assignments"):
        async with owner.begin() as conn:
            await conn.execute(
                text("UPDATE assets SET state = 'assigned' WHERE id = :id"), {"id": asset_id}
            )


async def test_open_assignment_without_assigned_state_cannot_commit(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    asset_id = await make_stocked(client, tenant)
    with pytest.raises((DBAPIError, IntegrityError), match="disagrees with its open assignments"):
        async with owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO assignments (tenant_id, asset_id, user_id, assigned_by, assigned_at) "
                    "VALUES (:t, :a, :u, :u, now())"
                ),
                {"t": tenant.tenant_id, "a": asset_id, "u": tenant.admin_id},
            )


async def test_a_second_open_assignment_violates_the_partial_unique_index(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    token = await admin_token(client, tenant)
    created = (await create_asset(client, token)).json()
    moved = (await transition(client, token, created, "in_stock")).json()
    assigned = await client.post(
        f"/api/v1/assets/{created['id']}/assignments",
        headers={**bearer(token), **if_match(moved["version"])},
        json={"user_id": str(tenant.admin_id)},
    )
    assert assigned.status_code == 201
    with pytest.raises(IntegrityError, match="ux_assignments_open"):
        async with owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO assignments (tenant_id, asset_id, user_id, assigned_by, assigned_at) "
                    "VALUES (:t, :a, :u, :u, now())"
                ),
                {"t": tenant.tenant_id, "a": uuid.UUID(created["id"]), "u": tenant.admin_id},
            )


async def test_history_rows_must_follow_an_allowed_transition(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    asset_id = await make_stocked(client, tenant)
    with pytest.raises(IntegrityError, match="asset_state_history"):
        async with owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO asset_state_history (tenant_id, asset_id, from_state, to_state, actor_id) "
                    "VALUES (:t, :a, 'procured', 'disposed', :u)"
                ),
                {"t": tenant.tenant_id, "a": asset_id, "u": tenant.admin_id},
            )


async def test_history_is_append_only_for_the_app_role(
    client: httpx.AsyncClient, tenant: TenantFixture, app_engine: AsyncEngine
) -> None:
    asset_id = await make_stocked(client, tenant)
    for statement in (
        "DELETE FROM asset_state_history WHERE asset_id = :a",
        "UPDATE asset_state_history SET reason = 'x' WHERE asset_id = :a",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_engine.begin() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"),
                    {"t": str(tenant.tenant_id)},
                )
                await conn.execute(text(statement), {"a": asset_id})


async def test_rls_blocks_cross_tenant_references_and_reads(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    app_engine: AsyncEngine,
    integration_settings: Callable[..., Settings],
) -> None:
    other = await make_tenant(integration_settings(), "dbrules-other")
    asset_id = await make_stocked(client, other)
    async with app_engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant.tenant_id)}
        )
        count = (
            await conn.execute(text("SELECT count(*) FROM assets WHERE id = :a"), {"a": asset_id})
        ).scalar_one()
    assert count == 0
    with pytest.raises(IntegrityError, match="foreign key"):
        async with app_engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant.tenant_id)}
            )
            await conn.execute(
                text(
                    "INSERT INTO assignments (tenant_id, asset_id, user_id, assigned_by, assigned_at) "
                    "VALUES (:t, :a, :u, :u, now())"
                ),
                {"t": tenant.tenant_id, "a": asset_id, "u": tenant.admin_id},
            )
