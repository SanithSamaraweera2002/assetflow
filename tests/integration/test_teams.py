"""Teams: management, membership rules, owning team on tickets, who hears about new tickets."""

from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow import worker
from assetflow.container import build_container
from assetflow.platform.config import Settings
from assetflow.platform.resources import build_resources, close_resources
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    if_match,
    make_tenant,
    user_token,
)
from tests.integration.test_outbox_worker import FakeApp, notifications
from tests.integration.test_tickets_api import open_ticket

pytestmark = pytest.mark.integration


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "teams")


async def new_team(client: httpx.AsyncClient, token: str, name: str = "Service desk") -> Any:
    response = await client.post(
        "/api/v1/teams", headers=bearer(token), json={"name": name, "description": "First line"}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_admin_manages_teams_and_members(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    tech, tech_id = await user_token(client, admin, tenant, "technician")
    _req, req_id = await user_token(client, admin, tenant, "requester")
    team = await new_team(client, admin)
    assert team["member_ids"] == []
    clash = await client.post("/api/v1/teams", headers=bearer(admin), json={"name": "SERVICE DESK"})
    assert clash.status_code == 409 and clash.json()["code"] == "team.name_taken"

    base = f"/api/v1/teams/{team['id']}"
    added = await client.put(f"{base}/members/{tech_id}", headers=bearer(admin))
    assert added.status_code == 200 and added.json()["member_ids"] == [tech_id]
    again = await client.put(f"{base}/members/{tech_id}", headers=bearer(admin))
    assert again.json()["member_ids"] == [tech_id]  # idempotent
    for bad in (req_id, str(uuid4())):  # requesters and strangers cannot join
        refused = await client.put(f"{base}/members/{bad}", headers=bearer(admin))
        assert refused.status_code == 422 and refused.json()["code"] == "team.invalid_member"

    listed = await client.get("/api/v1/teams", headers=bearer(tech))  # staff may read
    assert [t["name"] for t in listed.json()] == ["Service desk"]
    renamed = await client.patch(
        base,
        headers={**bearer(admin), **if_match(team["version"])},
        json={"name": "Help desk"},
    )
    assert renamed.json()["name"] == "Help desk" and renamed.json()["version"] == 2
    stale = await client.patch(
        base, headers={**bearer(admin), **if_match(1)}, json={"description": "x"}
    )
    assert stale.status_code == 412
    removed = await client.delete(f"{base}/members/{tech_id}", headers=bearer(admin))
    assert removed.json()["member_ids"] == []
    assert (await client.delete(base, headers=bearer(admin))).status_code == 204
    assert (await client.get(base, headers=bearer(admin))).status_code == 404


async def test_ticket_team_is_staff_only_and_validated(
    client: httpx.AsyncClient, tenant: TenantFixture, integration_settings: Callable[..., Settings]
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    team = await new_team(client, admin)
    forbidden = await client.post(
        "/api/v1/tickets",
        headers=bearer(req),
        json={"title": "x", "description": "", "team_id": team["id"]},
    )
    assert forbidden.status_code == 403
    ticket = await open_ticket(client, admin, team_id=team["id"])
    assert ticket["team_id"] == team["id"]
    unknown = await client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        headers={**bearer(admin), **if_match(ticket["version"])},
        json={"team_id": str(uuid4())},
    )
    assert unknown.status_code == 422 and unknown.json()["code"] == "ticket.invalid_reference"
    other = await make_tenant(integration_settings(), "teams-other")
    other_admin = await admin_token(client, other)
    foreign = await client.get(f"/api/v1/teams/{team['id']}", headers=bearer(other_admin))
    assert foreign.status_code == 404  # another tenant cannot see it
    cross = await client.post(
        "/api/v1/tickets",
        headers=bearer(other_admin),
        json={"title": "x", "description": "", "team_id": team["id"]},
    )
    assert cross.status_code == 422  # nor attach a ticket to it
    deleted = await client.delete(f"/api/v1/teams/{team['id']}", headers=bearer(admin))
    assert deleted.status_code == 204
    fresh = await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(admin))
    assert fresh.json()["team_id"] is None  # the ticket survives its team


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


async def test_new_tickets_reach_the_team_or_else_the_admins(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
    owner: AsyncEngine,
) -> None:
    settings = integration_settings()
    resources = build_resources(settings)
    worker._container = build_container(settings, resources)
    try:
        async with owner.begin() as conn:
            await conn.execute(text("UPDATE outbox_events SET published_at = now()"))
        admin = await admin_token(client, tenant)
        member, member_id = await user_token(client, admin, tenant, "technician")
        outsider, _ = await user_token(client, admin, tenant, "technician")
        req, req_id = await user_token(client, admin, tenant, "requester")
        team = await new_team(client, admin)
        await client.put(f"/api/v1/teams/{team['id']}/members/{member_id}", headers=bearer(admin))
        await open_ticket(
            client, admin, team_id=team["id"], title="Team ticket", requester_id=req_id
        )
        await open_ticket(client, req, title="Unowned ticket")

        app = FakeApp()
        await worker.relay_once(app)  # type: ignore[arg-type]
        for job in app.deferred:
            await worker.deliver(UUID(job["event_id"]), UUID(job["tenant_id"]))

        heard = [n["message"] for n in await notifications(client, member)]
        assert any("New ticket" in m and "Team ticket" in m for m in heard)
        assert not any("Unowned" in m for m in heard)  # admins hear about unowned tickets
        assert await notifications(client, outsider) == []
        admin_heard = [n["message"] for n in await notifications(client, admin)]
        assert any("Unowned ticket" in m for m in admin_heard)
        assert not any("Team ticket" in m for m in admin_heard)
        assert any("received" in n["message"] for n in await notifications(client, req))
    finally:
        worker._container = None
        await close_resources(resources)
