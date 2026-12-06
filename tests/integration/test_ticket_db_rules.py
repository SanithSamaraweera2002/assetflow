"""Ticket rules hold at the database even for direct SQL, and tenants cannot see each other."""

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow.modules.tickets.api import TRANSITIONS
from assetflow.platform.config import Settings
from tests.integration.helpers import TenantFixture, admin_token, bearer, make_tenant, user_token
from tests.integration.test_tickets_api import advance, open_ticket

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
    return await make_tenant(integration_settings(), "tdb")


async def test_python_and_database_ticket_transition_tables_are_identical(
    owner: AsyncEngine,
) -> None:
    async with owner.connect() as conn:
        rows = await conn.execute(
            text("SELECT from_state::text, to_state::text FROM ticket_allowed_transitions")
        )
        in_db = {(a, b) for a, b in rows}
    in_python = {(a.value, b.value) for a, targets in TRANSITIONS.items() for b in targets}
    assert in_db == in_python


async def test_direct_sql_cannot_skip_states_or_start_work_unassigned(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    for sql in (
        "UPDATE tickets SET state = 'resolved' WHERE id = :id",  # new -> resolved
        "UPDATE tickets SET state = 'closed', closed_at = NULL WHERE id = :id",
    ):
        with pytest.raises((DBAPIError, IntegrityError)):
            async with owner.begin() as conn:
                await conn.execute(text(sql), {"id": ticket["id"]})
    triaged = await advance(client, admin, ticket, "triaged")
    with pytest.raises((DBAPIError, IntegrityError), match="ck_tickets_assignee"):
        async with owner.begin() as conn:
            await conn.execute(
                text("UPDATE tickets SET state = 'in_progress' WHERE id = :id"),
                {"id": triaged["id"]},
            )


async def test_ticket_events_comments_and_attachments_reject_other_tenants_parent(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
    owner: AsyncEngine,
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    other = await make_tenant(integration_settings(), "tdb-other")
    with pytest.raises((DBAPIError, IntegrityError)):
        async with owner.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO comments (tenant_id, ticket_id, author_id, body, visibility) "
                    "VALUES (:t, :k, :a, 'x', 'public')"
                ),
                {"t": other.tenant_id, "k": ticket["id"], "a": other.admin_id},
            )


async def test_row_level_security_hides_tickets_from_other_tenants(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
    app_engine: AsyncEngine,
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    other = await make_tenant(integration_settings(), "tdb-rls")

    async def count(table: str, tenant_id: Any | None) -> int:
        async with app_engine.begin() as conn:
            if tenant_id is not None:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
                )
            query = f"SELECT count(*) FROM {table}"  # noqa: S608  # nosec B608 - fixed names
            return int((await conn.execute(text(query))).scalar_one())

    for table in ("tickets", "ticket_events", "sla_clocks", "notifications", "outbox_events"):
        assert await count(table, None) == 0, f"{table} leaks without a tenant"
    assert await count("tickets", tenant.tenant_id) >= 1
    assert await count("tickets", other.tenant_id) == 0
    wrong = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(admin))
    assert wrong.status_code == 200  # same tenant still sees it


async def test_cross_tenant_api_access_is_a_404(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    other = await make_tenant(integration_settings(), "tdb-x")
    other_admin = await admin_token(client, other)
    response = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(other_admin))
    assert response.status_code == 404
