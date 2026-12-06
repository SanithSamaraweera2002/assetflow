"""Outbox relay, idempotent consumers, notifications, and the SLA breach sweep."""

from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow import worker
from assetflow.container import build_container
from assetflow.platform.config import Settings
from assetflow.platform.resources import build_resources, close_resources
from tests.integration.helpers import TenantFixture, admin_token, bearer, make_tenant, user_token
from tests.integration.test_tickets_api import advance, open_ticket

pytestmark = pytest.mark.integration


class FakeTask:
    def __init__(self, sink: list[dict[str, str]]) -> None:
        self._sink = sink

    async def defer_async(self, **kwargs: str) -> int:
        self._sink.append(kwargs)
        return len(self._sink)


class FakeApp:
    """Stands in for Procrastinate: records what the relay defers."""

    def __init__(self) -> None:
        self.deferred: list[dict[str, str]] = []

    def configure_task(self, name: str) -> FakeTask:
        assert name == "deliver_event"
        return FakeTask(self.deferred)


@pytest.fixture
async def settings(integration_settings: Callable[..., Settings]) -> Settings:
    return integration_settings()


@pytest.fixture
async def tenant(settings: Settings) -> TenantFixture:
    return await make_tenant(settings, "outbox")


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def wired(settings: Settings, owner: AsyncEngine) -> AsyncIterator[None]:
    """Point the worker at the test database and drain events left by other tests."""
    resources = build_resources(settings)
    worker._container = build_container(settings, resources)
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE outbox_events SET published_at = now()"))
    yield
    worker._container = None
    await close_resources(resources)


async def notifications(client: httpx.AsyncClient, token: str) -> list[dict[str, Any]]:
    response = await client.get("/api/v1/me/notifications", headers=bearer(token))
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def pump(app: FakeApp) -> int:
    count = await worker.relay_once(app)  # type: ignore[arg-type]
    for job in list(app.deferred):
        await worker.deliver(UUID(job["event_id"]), UUID(job["tenant_id"]))
    app.deferred.clear()
    return count


async def test_events_flow_from_outbox_to_notifications(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin = await admin_token(client, tenant)
    tech, tech_id = await user_token(client, admin, tenant, "technician")
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    ticket = await advance(client, tech, ticket, "triaged", "in_progress")
    await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments", headers=bearer(tech), json={"body": "Update"}
    )
    assert await notifications(client, req) == []  # nothing before the worker runs

    app = FakeApp()
    assert await pump(app) >= 4
    assert await pump(app) == 0  # published events are not relayed twice

    seen = [n["message"] for n in await notifications(client, req)]
    assert any("received" in m for m in seen)
    assert any("moved from triaged to in_progress" in m for m in seen)
    assert any("New comment" in m for m in seen)
    assert not any("assigned" in m and "You were" in m for m in seen)
    # self-assignment by the actor notifies nobody but the requester
    assert not any("You were assigned" in n["message"] for n in await notifications(client, tech))
    fresh = await open_ticket(client, req)
    assigned = await client.patch(
        f"/api/v1/tickets/{fresh['id']}",
        headers={**bearer(admin), "If-Match": f'"v{fresh["version"]}"'},
        json={"assignee_id": tech_id},
    )
    assert assigned.status_code == 200, assigned.text
    await pump(app)
    assert any("You were assigned" in n["message"] for n in await notifications(client, tech))
    # the actor is not told about their own actions
    assert not any("moved from triaged" in n["message"] for n in await notifications(client, tech))


async def test_redelivery_is_a_no_op(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    await open_ticket(client, req)
    app = FakeApp()
    await worker.relay_once(app)  # type: ignore[arg-type]
    job = app.deferred[-1]
    first = await worker.deliver(UUID(job["event_id"]), UUID(job["tenant_id"]))
    again = await worker.deliver(UUID(job["event_id"]), UUID(job["tenant_id"]))
    assert (first, again) == (True, False)
    for other in app.deferred[:-1]:
        await worker.deliver(UUID(other["event_id"]), UUID(other["tenant_id"]))
    assert len(await notifications(client, req)) == 1


async def test_notifications_are_private_and_markable_read(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin = await admin_token(client, tenant)
    mine, _ = await user_token(client, admin, tenant, "requester")
    theirs, _ = await user_token(client, admin, tenant, "requester")
    await open_ticket(client, mine)
    await pump(FakeApp())
    [note] = await notifications(client, mine)
    assert await notifications(client, theirs) == []
    stranger = await client.post(
        f"/api/v1/me/notifications/{note['id']}/read", headers=bearer(theirs)
    )
    assert stranger.status_code == 404
    ok = await client.post(f"/api/v1/me/notifications/{note['id']}/read", headers=bearer(mine))
    assert ok.status_code == 204
    unread = await client.get("/api/v1/me/notifications?unread_only=true", headers=bearer(mine))
    assert unread.json()["items"] == []
    assert len(await notifications(client, mine)) == 1


async def test_outbox_event_rolls_back_with_its_transaction(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine, wired: None
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    async with owner.connect() as conn:
        before = (await conn.execute(text("SELECT count(*) FROM outbox_events"))).scalar_one()
    rejected = await client.post(
        "/api/v1/tickets",
        headers=bearer(req),
        json={"title": "x", "asset_id": "00000000-0000-0000-0000-000000000001"},
    )
    assert rejected.status_code == 422
    async with owner.connect() as conn:
        after = (await conn.execute(text("SELECT count(*) FROM outbox_events"))).scalar_one()
    assert after == before


async def test_sla_sweep_marks_overdue_clock_once_and_notifies(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine, wired: None
) -> None:
    admin = await admin_token(client, tenant)
    tech, _ = await user_token(client, admin, tenant, "technician")
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    ticket = await advance(client, tech, ticket, "triaged", "in_progress")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE sla_clocks SET due_at = now() - interval '1 hour' "
                "WHERE ticket_id = :t AND target = 'resolution'"
            ),
            {"t": ticket["id"]},
        )
    c = worker.container()
    from assetflow.modules.tickets.api import ticket_brief  # noqa: PLC0415

    assert await c.sla.sweep(ticket_brief) == 1
    assert await c.sla.sweep(ticket_brief) == 0  # a breach is announced once
    await pump(FakeApp())
    shown = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(tech))).json()
    resolution = next(x for x in shown["sla"] if x["target"] == "resolution")
    assert resolution["breached_at"] is not None
    assert any("breached" in n["message"] for n in await notifications(client, tech))


def test_retry_backoff_grows_and_stops() -> None:
    strategy = worker.JitteredBackoff(max_attempts=4, base_s=2)

    class Job:
        def __init__(self, attempts: int) -> None:
            self.attempts = attempts

    def decide(attempts: int) -> Any:
        return strategy.get_retry_decision(exception=RuntimeError(), job=Job(attempts))  # type: ignore[arg-type]

    assert decide(0) is not None
    assert decide(2) is not None
    assert decide(3) is None  # fourth failure: stays failed (the dead letter)
    assert strategy.delay(0) < strategy.delay(3)
