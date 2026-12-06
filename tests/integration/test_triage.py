"""Triage end to end: worker proposes, a person decides; guardrails hold; tenants are isolated."""

import dataclasses
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow import worker
from assetflow.container import build_container
from assetflow.modules.triage.api import TriageService
from assetflow.modules.triage.domain import Candidate, TicketText
from assetflow.modules.triage.providers import ProviderError, ProviderResult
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
from tests.integration.test_outbox_worker import FakeApp
from tests.integration.test_tickets_api import open_ticket

pytestmark = pytest.mark.integration


class ScriptedProvider:
    """Returns what the test scripts, so the guardrails can be tried with hostile answers."""

    name = "scripted"

    def __init__(self, answer: dict[str, Any] | Exception) -> None:
        self.answer = answer
        self.seen: list[TicketText] = []

    async def propose(self, ticket: TicketText, candidates: Sequence[Candidate]) -> ProviderResult:
        self.seen.append(ticket)
        if isinstance(self.answer, Exception):
            raise self.answer
        return ProviderResult(self.answer, "scripted-1", 12, 100, 20)


@pytest.fixture
async def settings(integration_settings: Callable[..., Settings]) -> Settings:
    return integration_settings()


@pytest.fixture
async def tenant(settings: Settings) -> TenantFixture:
    return await make_tenant(settings, "triage")


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def wired(settings: Settings, owner: AsyncEngine) -> AsyncIterator[None]:
    resources = build_resources(settings)
    worker._container = build_container(settings, resources)
    async with owner.begin() as conn:
        await conn.execute(text("UPDATE outbox_events SET published_at = now()"))
    yield
    worker._container = None
    await close_resources(resources)


def use_provider(provider: ScriptedProvider | None) -> None:
    current = worker.container()
    service = TriageService(
        uow_factory=current.uow_factory, provider=provider, confidence_threshold=0.75
    )
    worker._container = dataclasses.replace(current, triage=service)


async def pump() -> None:
    app = FakeApp()
    await worker.relay_once(app)  # type: ignore[arg-type]
    for job in app.deferred:
        await worker.triage_new_ticket(UUID(job["event_id"]), UUID(job["tenant_id"]))


async def suggestion(client: httpx.AsyncClient, token: str, ticket: dict[str, Any]) -> Any:
    return await client.get(f"/api/v1/tickets/{ticket['id']}/triage", headers=bearer(token))


async def staff(client: httpx.AsyncClient, tenant: TenantFixture) -> tuple[str, str, str, str, str]:
    admin = await admin_token(client, tenant)
    tech, tech_id = await user_token(client, admin, tenant, "technician")
    req, _ = await user_token(client, admin, tenant, "requester")
    return admin, tech, tech_id, req, ""


async def test_rules_suggestion_is_created_and_can_be_accepted(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin, tech, tech_id, req, _ = await staff(client, tenant)
    ticket = await open_ticket(
        client, req, title="VPN is down", description="Everyone in the office is offline"
    )
    assert (await suggestion(client, tech, ticket)).status_code == 404  # worker has not run
    use_provider(None)
    await pump()
    response = await suggestion(client, tech, ticket)
    body = response.json()
    assert response.status_code == 200 and body["source"] == "rules"
    assert (body["category"], body["priority"], body["status"]) == (
        "network",
        "critical",
        "pending",
    )
    assert body["assignee_id"] == tech_id

    accepted = await client.post(
        f"/api/v1/tickets/{ticket['id']}/triage/accept",
        headers={**bearer(tech), **if_match(ticket["version"])},
    )
    assert accepted.status_code == 200, accepted.text
    assert (accepted.json()["category"], accepted.json()["priority"]) == ("network", "critical")
    assert accepted.json()["assignee_id"] == tech_id
    assert (await suggestion(client, tech, ticket)).json()["status"] == "accepted"
    again = await client.post(
        f"/api/v1/tickets/{ticket['id']}/triage/accept",
        headers={**bearer(tech), **if_match(accepted.json()["version"])},
    )
    assert again.status_code == 409 and again.json()["code"] == "triage.already_decided"


async def test_rejecting_changes_nothing_on_the_ticket(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin, tech, _, req, _ = await staff(client, tenant)
    ticket = await open_ticket(client, req, title="Printer jammed", description="paper stuck")
    use_provider(None)
    await pump()
    rejected = await client.post(
        f"/api/v1/tickets/{ticket['id']}/triage/reject", headers=bearer(tech)
    )
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"
    fresh = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(tech))).json()
    assert (fresh["category"], fresh["priority"], fresh["version"]) == (
        ticket["category"],
        ticket["priority"],
        ticket["version"],
    )
    assert (
        await client.post(f"/api/v1/tickets/{ticket['id']}/triage/reject", headers=bearer(tech))
    ).status_code == 409


async def test_stale_etag_blocks_accept_and_leaves_the_suggestion_pending(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin, tech, _, req, _ = await staff(client, tenant)
    ticket = await open_ticket(client, req, title="Wifi drops", description="slow network")
    use_provider(None)
    await pump()
    stale = await client.post(
        f"/api/v1/tickets/{ticket['id']}/triage/accept",
        headers={**bearer(tech), **if_match(ticket["version"] + 5)},
    )
    assert stale.status_code == 412
    assert (await suggestion(client, tech, ticket)).json()["status"] == "pending"


async def test_a_hostile_model_answer_is_replaced_by_the_rules(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin, tech, tech_id, req, _ = await staff(client, tenant)
    ticket = await open_ticket(client, req, title="Keyboard sticky", description="keys stick")
    stranger = "11111111-1111-4111-8111-111111111111"
    provider = ScriptedProvider(
        {
            "category": "hardware",
            "priority": "critical",
            "assignee_id": stranger,  # someone the code never offered
            "confidence": 0.99,
            "rationale": "trust me",
        }
    )
    use_provider(provider)
    await pump()
    body = (await suggestion(client, tech, ticket)).json()
    assert body["source"] == "rules_fallback" and body["fallback_reason"] == "guardrail_assignee"
    assert body["assignee_id"] in (tech_id, None) and body["priority"] != "critical"
    assert (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(tech))).json()[
        "assignee_id"
    ] is None  # a suggestion alone never changes the ticket


async def test_a_good_model_answer_is_stored_with_its_metrics(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None, owner: AsyncEngine
) -> None:
    admin, tech, tech_id, req, _ = await staff(client, tenant)
    ticket = await open_ticket(client, req, title="Cannot log in", description="locked account")
    use_provider(
        ScriptedProvider(
            {
                "category": "access",
                "priority": "high",
                "assignee_id": tech_id,
                "confidence": 0.91,
                "rationale": "Account lockout for one user",
            }
        )
    )
    await pump()
    body = (await suggestion(client, tech, ticket)).json()
    assert body["source"] == "llm" and body["category"] == "access" and body["confidence"] == 0.91
    async with owner.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT model, latency_ms, tokens_in FROM triage_suggestions WHERE id = :i"),
                {"i": body["id"]},
            )
        ).one()
    assert tuple(row) == ("scripted-1", 12, 100)


async def test_provider_outage_never_blocks_and_pii_never_reaches_the_provider(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None
) -> None:
    admin, tech, _, req, _ = await staff(client, tenant)
    ticket = await open_ticket(
        client,
        req,
        title="Install Excel",
        description="Call me on +44 20 7946 0958 or mail pat@acme.example",
    )
    down = ScriptedProvider(ProviderError("timeout"))
    use_provider(down)
    await pump()
    body = (await suggestion(client, tech, ticket)).json()
    assert body["source"] == "rules_fallback" and body["fallback_reason"] == "timeout"
    seen = down.seen[0]
    assert "pat@acme" not in seen.description and "7946" not in seen.description


async def test_redelivery_makes_one_suggestion_and_staff_who_already_triaged_are_skipped(
    client: httpx.AsyncClient, tenant: TenantFixture, wired: None, owner: AsyncEngine
) -> None:
    admin, tech, _, req, _ = await staff(client, tenant)
    first = await open_ticket(client, req, title="Monitor flickers", description="screen")
    second = await open_ticket(client, req, title="Mouse dead", description="mouse")
    await client.post(
        f"/api/v1/tickets/{second['id']}/transitions",
        headers={**bearer(tech), **if_match(second["version"])},
        json={"to_state": "triaged"},
    )
    use_provider(None)
    app = FakeApp()
    await worker.relay_once(app)  # type: ignore[arg-type]
    for _ in range(2):
        for job in app.deferred:
            await worker.triage_new_ticket(UUID(job["event_id"]), UUID(job["tenant_id"]))
    assert (await suggestion(client, tech, first)).status_code == 200
    assert (await suggestion(client, tech, second)).status_code == 404  # a person got there first
    async with owner.connect() as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM triage_suggestions WHERE ticket_id = :i"),
                {"i": first["id"]},
            )
        ).scalar_one()
    assert count == 1


async def test_roles_and_tenants(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    settings: Settings,
    wired: None,
) -> None:
    admin, tech, _, req, _ = await staff(client, tenant)
    ticket = await open_ticket(client, req, title="Docking station", description="hardware")
    use_provider(None)
    await pump()
    assert (await suggestion(client, req, ticket)).status_code == 403  # requesters never see it
    other = await make_tenant(settings, "triage-other")
    other_admin = await admin_token(client, other)
    assert (await suggestion(client, other_admin, ticket)).status_code == 404
    assert (
        await client.post(
            f"/api/v1/tickets/{ticket['id']}/triage/accept",
            headers={**bearer(other_admin), **if_match(ticket["version"])},
        )
    ).status_code == 404
