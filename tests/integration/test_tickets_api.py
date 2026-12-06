"""Ticket lifecycle through the real API: roles, state machine, visibility, SLA clocks."""

import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    if_match,
    make_tenant,
    user_token,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "tickets")


@pytest.fixture
async def admin(client: httpx.AsyncClient, tenant: TenantFixture) -> str:
    return await admin_token(client, tenant)


@pytest.fixture
async def tech(client: httpx.AsyncClient, tenant: TenantFixture, admin: str) -> tuple[str, str]:
    return await user_token(client, admin, tenant, "technician")


@pytest.fixture
async def req(client: httpx.AsyncClient, tenant: TenantFixture, admin: str) -> tuple[str, str]:
    return await user_token(client, admin, tenant, "requester")


async def open_ticket(client: httpx.AsyncClient, token: str, **overrides: Any) -> dict[str, Any]:
    body = {"title": "Laptop will not boot", "description": "Black screen", "category": "hardware"}
    body.update(overrides)
    response = await client.post("/api/v1/tickets", headers=bearer(token), json=body)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def move(
    client: httpx.AsyncClient, token: str, ticket: dict[str, Any], to_state: str
) -> httpx.Response:
    return await client.post(
        f"/api/v1/tickets/{ticket['id']}/transitions",
        headers={**bearer(token), **if_match(ticket["version"])},
        json={"to_state": to_state},
    )


async def advance(
    client: httpx.AsyncClient, token: str, ticket: dict[str, Any], *states: str
) -> dict[str, Any]:
    for state in states:
        response = await move(client, token, ticket, state)
        assert response.status_code == 200, (state, response.text)
        ticket = response.json()
    return ticket


def clocks(ticket: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {c["target"]: c for c in ticket["sla"]}


async def test_requester_creates_ticket_with_defaults_and_running_response_clock(
    client: httpx.AsyncClient, req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    assert ticket["state"] == "new"
    assert ticket["priority"] == "medium"
    assert ticket["requester_id"] == req[1]
    assert ticket["number_label"] == f"TKT-{ticket['number']:06d}"
    assert clocks(ticket)["response"]["state"] == "running"
    assert clocks(ticket)["resolution"]["state"] == "pending"


async def test_requester_cannot_choose_priority_or_requester(
    client: httpx.AsyncClient, req: tuple[str, str], tech: tuple[str, str]
) -> None:
    for extra in ({"priority": "critical"}, {"requester_id": tech[1]}):
        response = await client.post(
            "/api/v1/tickets", headers=bearer(req[0]), json={"title": "x", **extra}
        )
        assert response.status_code == 403, extra
        assert response.json()["code"] == "ticket.field_forbidden"


async def test_staff_can_raise_on_behalf_of_requester_with_priority(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, tech[0], priority="critical", requester_id=req[1])
    assert ticket["requester_id"] == req[1]
    assert ticket["priority"] == "critical"


async def test_happy_path_and_self_assignment(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    ticket = await advance(client, tech[0], ticket, "triaged")
    assert clocks(ticket)["response"]["state"] == "stopped"
    assert clocks(ticket)["resolution"]["state"] == "running"
    ticket = await advance(client, tech[0], ticket, "in_progress")
    assert ticket["assignee_id"] == tech[1]
    ticket = await advance(client, tech[0], ticket, "waiting")
    assert clocks(ticket)["resolution"]["state"] == "paused"
    ticket = await advance(client, tech[0], ticket, "in_progress", "resolved")
    assert clocks(ticket)["resolution"]["state"] == "stopped"
    assert ticket["resolved_at"] is not None
    ticket = await advance(client, req[0], ticket, "closed")
    assert ticket["closed_at"] is not None


async def test_illegal_transition_lists_allowed_moves(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    response = await move(client, tech[0], ticket, "resolved")
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "ticket.illegal_transition"
    assert sorted(body["allowed_transitions"]) == ["closed", "triaged"]


async def test_requester_may_only_make_their_own_moves(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    denied = await move(client, req[0], ticket, "triaged")
    assert denied.status_code == 403
    assert denied.json()["code"] == "ticket.transition_forbidden"
    ticket = await advance(client, tech[0], ticket, "triaged", "in_progress", "resolved")
    reopened = await move(client, req[0], ticket, "in_progress")
    assert reopened.status_code == 200
    assert clocks(reopened.json())["resolution"]["state"] == "running"


async def test_other_requesters_cannot_see_or_touch_a_ticket(
    client: httpx.AsyncClient, tenant: TenantFixture, admin: str, req: tuple[str, str]
) -> None:
    other, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req[0])
    for method, path in (
        ("GET", f"/api/v1/tickets/{ticket['id']}"),
        ("GET", f"/api/v1/tickets/{ticket['id']}/comments"),
        ("GET", f"/api/v1/tickets/{ticket['id']}/events"),
    ):
        response = await client.request(method, path, headers=bearer(other))
        assert response.status_code == 404, path
    listed = await client.get("/api/v1/tickets", headers=bearer(other))
    assert listed.json()["items"] == []
    assert (await move(client, other, ticket, "closed")).status_code == 404


async def test_internal_comments_are_hidden_from_requesters(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    url = f"/api/v1/tickets/{ticket['id']}/comments"
    internal = await client.post(
        url, headers=bearer(tech[0]), json={"body": "likely the SSD", "visibility": "internal"}
    )
    assert internal.status_code == 201
    public = await client.post(url, headers=bearer(tech[0]), json={"body": "Looking into it"})
    assert public.status_code == 201
    forbidden = await client.post(
        url, headers=bearer(req[0]), json={"body": "sneaky", "visibility": "internal"}
    )
    assert forbidden.status_code == 403
    seen_by_requester = (await client.get(url, headers=bearer(req[0]))).json()["items"]
    assert [c["body"] for c in seen_by_requester] == ["Looking into it"]
    seen_by_staff = (await client.get(url, headers=bearer(tech[0]))).json()["items"]
    assert len(seen_by_staff) == 2


async def test_first_public_staff_comment_stops_the_response_clock(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        headers=bearer(tech[0]),
        json={"body": "internal note", "visibility": "internal"},
    )
    still = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(tech[0]))).json()
    assert clocks(still)["response"]["state"] == "running"
    await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments",
        headers=bearer(tech[0]),
        json={"body": "Hello, on it"},
    )
    done = (await client.get(f"/api/v1/tickets/{ticket['id']}", headers=bearer(tech[0]))).json()
    assert clocks(done)["response"]["state"] == "stopped"


async def test_closed_tickets_are_read_only(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await advance(client, req[0], await open_ticket(client, req[0]), "closed")
    commented = await client.post(
        f"/api/v1/tickets/{ticket['id']}/comments", headers=bearer(tech[0]), json={"body": "late"}
    )
    assert commented.status_code == 409
    assert commented.json()["code"] == "ticket.closed"
    patched = await client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        headers={**bearer(tech[0]), **if_match(ticket["version"])},
        json={"title": "changed"},
    )
    assert patched.status_code == 409


async def test_update_requires_current_etag_and_valid_assignee(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    url = f"/api/v1/tickets/{ticket['id']}"
    ok = await client.patch(
        url, headers={**bearer(tech[0]), **if_match(ticket["version"])}, json={"priority": "high"}
    )
    assert ok.status_code == 200
    assert ok.json()["priority"] == "high"
    stale = await client.patch(
        url, headers={**bearer(tech[0]), **if_match(ticket["version"])}, json={"title": "again"}
    )
    assert stale.status_code == 412
    ghost = await client.patch(
        url,
        headers={**bearer(tech[0]), **if_match(ok.json()["version"])},
        json={"assignee_id": str(uuid.uuid4())},
    )
    assert ghost.status_code == 422
    assert ghost.json()["code"] in {"ticket.invalid_reference", "asset.invalid_assignee"}
    requester_patch = await client.patch(
        url, headers={**bearer(req[0]), **if_match(ok.json()["version"])}, json={"title": "mine"}
    )
    assert requester_patch.status_code == 403


async def test_reprioritising_rescales_the_running_clock(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    before = clocks(ticket)["response"]["remaining_seconds"]
    response = await client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        headers={**bearer(tech[0]), **if_match(ticket["version"])},
        json={"priority": "critical"},
    )
    after = clocks(response.json())["response"]["remaining_seconds"]
    assert after < before  # medium 4h response -> critical 15min


async def test_idempotent_create_replays_the_same_ticket(
    client: httpx.AsyncClient, req: tuple[str, str]
) -> None:
    headers = {**bearer(req[0]), "Idempotency-Key": uuid.uuid4().hex}
    body = {"title": "Printer jam"}
    first = await client.post("/api/v1/tickets", headers=headers, json=body)
    second = await client.post("/api/v1/tickets", headers=headers, json=body)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert second.headers["Idempotent-Replayed"] == "true"
    mismatch = await client.post("/api/v1/tickets", headers=headers, json={"title": "Other"})
    assert mismatch.status_code == 422


async def test_attachment_metadata_is_validated(
    client: httpx.AsyncClient, req: tuple[str, str]
) -> None:
    ticket = await open_ticket(client, req[0])
    url = f"/api/v1/tickets/{ticket['id']}/attachments"
    good = {
        "filename": "screenshot.png",
        "content_type": "image/png",
        "size_bytes": 2048,
        "sha256": "a" * 64,
    }
    created = await client.post(url, headers=bearer(req[0]), json=good)
    assert created.status_code == 201, created.text
    for bad in (
        {**good, "content_type": "application/x-msdownload"},
        {**good, "size_bytes": 11 * 1024 * 1024},
        {**good, "filename": "../../etc/passwd"},
        {**good, "sha256": "xyz"},
    ):
        response = await client.post(url, headers=bearer(req[0]), json=bad)
        assert response.status_code == 422, bad
    listed = await client.get(url, headers=bearer(req[0]))
    assert len(listed.json()["items"]) == 1


async def test_listing_filters_and_paginates(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    for i in range(3):
        await open_ticket(client, req[0], title=f"Ticket {i}")
    page = (await client.get("/api/v1/tickets?limit=2", headers=bearer(req[0]))).json()
    assert len(page["items"]) == 2
    assert page["next_cursor"]
    rest = (
        await client.get(
            f"/api/v1/tickets?limit=2&cursor={page['next_cursor']}", headers=bearer(req[0])
        )
    ).json()
    assert len(rest["items"]) == 1
    ids = {t["id"] for t in page["items"]} | {t["id"] for t in rest["items"]}
    assert len(ids) == 3
    none = (await client.get("/api/v1/tickets?state=resolved", headers=bearer(tech[0]))).json()
    assert none["items"] == []


async def test_events_record_every_transition(
    client: httpx.AsyncClient, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    ticket = await advance(
        client, tech[0], await open_ticket(client, req[0]), "triaged", "in_progress"
    )
    events = (
        await client.get(f"/api/v1/tickets/{ticket['id']}/events", headers=bearer(req[0]))
    ).json()["items"]
    assert [e["to_state"] for e in events] == ["in_progress", "triaged", "new"]


async def test_sla_configuration_is_admin_write_staff_read(
    client: httpx.AsyncClient, admin: str, tech: tuple[str, str], req: tuple[str, str]
) -> None:
    assert (await client.get("/api/v1/sla/policies", headers=bearer(req[0]))).status_code == 403
    policies = await client.get("/api/v1/sla/policies", headers=bearer(tech[0]))
    assert policies.status_code == 200
    assert {p["priority"] for p in policies.json()} == {"critical", "high", "medium", "low"}
    forbidden = await client.put(
        "/api/v1/sla/calendar",
        headers=bearer(tech[0]),
        json={"tz": "UTC", "weekly_hours": {}, "holidays": []},
    )
    assert forbidden.status_code == 403
    bad = await client.put(
        "/api/v1/sla/calendar",
        headers=bearer(admin),
        json={"tz": "Mars/Base", "weekly_hours": {"mon": [["09:00", "17:00"]]}, "holidays": []},
    )
    assert bad.status_code == 422
