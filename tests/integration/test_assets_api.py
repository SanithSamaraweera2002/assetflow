"""Asset lifecycle through the real API: CRUD, transitions, assignment, concurrency, isolation."""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    asset_payload,
    bearer,
    create_asset,
    if_match,
    make_tenant,
    transition,
    user_token,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "assets")


@pytest.fixture
async def admin(client: httpx.AsyncClient, tenant: TenantFixture) -> str:
    return await admin_token(client, tenant)


async def new_asset(
    client: httpx.AsyncClient, token: str, **overrides: object
) -> dict[str, object]:
    response = await create_asset(client, token, **overrides)
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


async def in_stock(client: httpx.AsyncClient, token: str, **overrides: object) -> dict[str, object]:
    asset = await new_asset(client, token, **overrides)
    response = await transition(client, token, asset, "in_stock")
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


async def test_create_returns_etag_location_and_starts_procured(
    client: httpx.AsyncClient, admin: str
) -> None:
    response = await create_asset(client, admin)
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "procured"
    assert body["version"] == 1
    assert body["assigned_to"] is None
    assert response.headers["etag"] == '"v1"'
    assert response.headers["location"] == f"/api/v1/assets/{body['id']}"
    fetched = await client.get(f"/api/v1/assets/{body['id']}", headers=bearer(admin))
    assert fetched.json() == body


async def test_tag_is_unique_per_tenant_case_insensitively(
    client: httpx.AsyncClient, admin: str
) -> None:
    await new_asset(client, admin, tag="Dup-1")
    clash = await create_asset(client, admin, tag="dup-1")
    assert clash.status_code == 409
    assert clash.json()["code"] == "asset.tag_taken"


async def test_validation_rejects_inconsistent_assets(
    client: httpx.AsyncClient, admin: str
) -> None:
    cases: list[dict[str, object]] = [
        {"type": "license"},  # licence without seats
        {"license_seats": 5},  # seats on a laptop
        {"salvage_value": "5000.00"},  # salvage above cost
        {"purchase_cost": "-1"},
        {"useful_life_months": 0},
        {"state": "assigned"},  # unknown field: state cannot be set at creation
    ]
    for overrides in cases:
        response = await create_asset(client, admin, **overrides)
        assert response.status_code == 422, overrides


async def test_happy_path_assign_return_repair_retire_dispose_and_history(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    asset = await in_stock(client, admin)
    assigned = await client.post(
        f"/api/v1/assets/{asset['id']}/assignments",
        headers={**bearer(admin), **if_match(int(str(asset["version"])))},
        json={"user_id": str(tenant.admin_id), "reason": "new starter"},
    )
    assert assigned.status_code == 201, assigned.text
    assert assigned.json()["state"] == "assigned"
    assert assigned.json()["assigned_to"] == str(tenant.admin_id)

    returned = await client.post(
        f"/api/v1/assets/{asset['id']}/assignments/current/return",
        headers={**bearer(admin), **if_match(assigned.json()["version"])},
        json={},
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["state"] == "in_stock"
    assert returned.json()["assigned_to"] is None

    current = returned.json()
    for target in ("in_repair", "in_stock", "retired", "disposed"):
        step = await transition(client, admin, current, target)
        assert step.status_code == 200, (target, step.text)
        current = step.json()
    assert current["state"] == "disposed"

    history = (
        await client.get(f"/api/v1/assets/{asset['id']}/history", headers=bearer(admin))
    ).json()
    path = [(h["from_state"], h["to_state"]) for h in reversed(history["items"])]
    assert path == [
        (None, "procured"),
        ("procured", "in_stock"),
        ("in_stock", "assigned"),
        ("assigned", "in_stock"),
        ("in_stock", "in_repair"),
        ("in_repair", "in_stock"),
        ("in_stock", "retired"),
        ("retired", "disposed"),
    ]
    assignments = (
        await client.get(f"/api/v1/assets/{asset['id']}/assignments", headers=bearer(admin))
    ).json()["items"]
    assert len(assignments) == 1
    assert assignments[0]["returned_at"] is not None


async def test_illegal_transition_is_409_and_lists_allowed_targets(
    client: httpx.AsyncClient, admin: str
) -> None:
    asset = await new_asset(client, admin)  # procured
    response = await transition(client, admin, asset, "disposed")
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "asset.illegal_transition"
    assert set(body["allowed_transitions"]) == {"in_stock", "retired"}


async def test_assigned_state_is_only_reachable_through_assignment_commands(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    asset = await in_stock(client, admin)
    direct = await transition(client, admin, asset, "assigned")
    assert direct.status_code == 409
    assert direct.json()["code"] == "asset.use_assignment_command"
    assigned = (
        await client.post(
            f"/api/v1/assets/{asset['id']}/assignments",
            headers={**bearer(admin), **if_match(int(str(asset["version"])))},
            json={"user_id": str(tenant.admin_id)},
        )
    ).json()
    back = await transition(client, admin, assigned, "in_stock")
    assert back.json()["code"] == "asset.use_assignment_command"


async def test_sending_an_assigned_asset_to_repair_closes_the_assignment(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    asset = await in_stock(client, admin)
    assigned = (
        await client.post(
            f"/api/v1/assets/{asset['id']}/assignments",
            headers={**bearer(admin), **if_match(int(str(asset["version"])))},
            json={"user_id": str(tenant.admin_id)},
        )
    ).json()
    repair = await transition(client, admin, assigned, "in_repair")
    assert repair.status_code == 200
    assert repair.json()["assigned_to"] is None
    items = (
        await client.get(f"/api/v1/assets/{asset['id']}/assignments", headers=bearer(admin))
    ).json()["items"]
    assert items[0]["returned_at"] is not None


async def test_assignment_guards(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    licence = await in_stock(client, admin, type="license", license_seats=10, serial=None)
    not_assignable = await client.post(
        f"/api/v1/assets/{licence['id']}/assignments",
        headers={**bearer(admin), **if_match(int(str(licence["version"])))},
        json={"user_id": str(tenant.admin_id)},
    )
    assert not_assignable.json()["code"] == "asset.not_assignable"

    asset = await in_stock(client, admin)
    _, inactive_id = await user_token(client, admin, tenant, "requester")
    got = await client.get(f"/api/v1/users/{inactive_id}", headers=bearer(admin))
    patched = await client.patch(
        f"/api/v1/users/{inactive_id}",
        headers={**bearer(admin), **if_match(got.json()["version"])},
        json={"is_active": False},
    )
    assert patched.status_code == 200
    for bad in (inactive_id, str(uuid.uuid4())):
        response = await client.post(
            f"/api/v1/assets/{asset['id']}/assignments",
            headers={**bearer(admin), **if_match(int(str(asset["version"])))},
            json={"user_id": bad},
        )
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "asset.invalid_assignee"

    procured = await new_asset(client, admin)
    wrong_state = await client.post(
        f"/api/v1/assets/{procured['id']}/assignments",
        headers={**bearer(admin), **if_match(int(str(procured["version"])))},
        json={"user_id": str(tenant.admin_id)},
    )
    assert wrong_state.json()["code"] == "asset.illegal_transition"


async def test_if_match_is_required_and_stale_versions_are_rejected(
    client: httpx.AsyncClient, admin: str
) -> None:
    asset = await new_asset(client, admin)
    url = f"/api/v1/assets/{asset['id']}"
    missing = await client.patch(url, headers=bearer(admin), json={"name": "x"})
    assert missing.status_code == 428
    malformed = await client.patch(
        url, headers={**bearer(admin), "If-Match": "7"}, json={"name": "x"}
    )
    assert malformed.status_code == 400
    ok = await client.patch(url, headers={**bearer(admin), **if_match(1)}, json={"name": "Renamed"})
    assert ok.status_code == 200
    assert ok.json()["version"] == 2
    assert ok.headers["etag"] == '"v2"'
    stale = await client.patch(
        url, headers={**bearer(admin), **if_match(1)}, json={"name": "Again"}
    )
    assert stale.status_code == 412
    stale_transition = await transition(client, admin, asset, "in_stock")  # still thinks v1
    assert stale_transition.status_code == 412


async def test_patch_cannot_change_state_or_other_protected_fields(
    client: httpx.AsyncClient, admin: str
) -> None:
    asset = await new_asset(client, admin)
    for field, value in (("state", "retired"), ("version", 99), ("tag", "x"), ("tenant_id", "x")):
        response = await client.patch(
            f"/api/v1/assets/{asset['id']}",
            headers={**bearer(admin), **if_match(1)},
            json={field: value},
        )
        assert response.status_code == 422, field


async def test_two_racing_transitions_exactly_one_wins(
    client: httpx.AsyncClient, admin: str
) -> None:
    asset = await new_asset(client, admin)
    results = await asyncio.gather(
        transition(client, admin, asset, "in_stock"),
        transition(client, admin, asset, "retired"),
    )
    assert sorted(r.status_code for r in results) == [200, 412]


async def test_only_one_of_two_racing_assignments_succeeds(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    asset = await in_stock(client, admin)
    _, other_id = await user_token(client, admin, tenant, "requester")

    async def assign(user_id: str) -> httpx.Response:
        return await client.post(
            f"/api/v1/assets/{asset['id']}/assignments",
            headers={**bearer(admin), **if_match(int(str(asset["version"])))},
            json={"user_id": user_id},
        )

    results = await asyncio.gather(assign(str(tenant.admin_id)), assign(other_id))
    assert sorted(r.status_code for r in results) == [201, 412]


async def test_idempotent_create_replays_the_original_response(
    client: httpx.AsyncClient, admin: str
) -> None:
    key = str(uuid.uuid4())
    payload = asset_payload()
    first = await client.post(
        "/api/v1/assets", headers={**bearer(admin), "Idempotency-Key": key}, json=payload
    )
    second = await client.post(
        "/api/v1/assets", headers={**bearer(admin), "Idempotency-Key": key}, json=payload
    )
    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert second.headers["idempotent-replayed"] == "true"
    assert "idempotent-replayed" not in first.headers
    listing = (await client.get("/api/v1/assets?limit=200", headers=bearer(admin))).json()["items"]
    assert sum(1 for a in listing if a["tag"] == payload["tag"]) == 1


async def test_same_idempotency_key_with_a_different_body_is_rejected(
    client: httpx.AsyncClient, admin: str
) -> None:
    key = str(uuid.uuid4())
    headers = {**bearer(admin), "Idempotency-Key": key}
    assert (
        await client.post("/api/v1/assets", headers=headers, json=asset_payload())
    ).status_code == 201
    reuse = await client.post("/api/v1/assets", headers=headers, json=asset_payload())
    assert reuse.status_code == 422
    assert reuse.json()["code"] == "idempotency.key_reuse"
    bad = await client.post(
        "/api/v1/assets", headers={**bearer(admin), "Idempotency-Key": "nope"}, json=asset_payload()
    )
    assert bad.status_code == 400


async def test_concurrent_requests_with_one_key_create_exactly_one_asset(
    client: httpx.AsyncClient, admin: str
) -> None:
    key = str(uuid.uuid4())
    payload = asset_payload()
    responses = await asyncio.gather(
        *(
            client.post(
                "/api/v1/assets", headers={**bearer(admin), "Idempotency-Key": key}, json=payload
            )
            for _ in range(5)
        )
    )
    assert {r.status_code for r in responses} == {201}
    assert len({r.json()["id"] for r in responses}) == 1


async def test_failed_request_does_not_burn_its_idempotency_key(
    client: httpx.AsyncClient, admin: str
) -> None:
    asset = await new_asset(client, admin)  # procured: assigning is illegal
    key = str(uuid.uuid4())
    headers = {**bearer(admin), **if_match(1), "Idempotency-Key": key}
    url = f"/api/v1/assets/{asset['id']}/transitions"
    failed = await client.post(url, headers=headers, json={"to_state": "disposed"})
    assert failed.status_code == 409
    retried = await client.post(url, headers=headers, json={"to_state": "disposed"})
    assert retried.status_code == 409  # re-executed, not replayed from a stored success


async def test_requester_sees_only_assets_they_hold(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    mine = await in_stock(client, admin)
    other = await in_stock(client, admin)
    token, user_id = await user_token(client, admin, tenant, "requester")
    await client.post(
        f"/api/v1/assets/{mine['id']}/assignments",
        headers={**bearer(admin), **if_match(int(str(mine["version"])))},
        json={"user_id": user_id},
    )
    assert (
        await client.get(f"/api/v1/assets/{mine['id']}", headers=bearer(token))
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/assets/{other['id']}", headers=bearer(token))
    ).status_code == 404
    held = (await client.get("/api/v1/me/assets", headers=bearer(token))).json()
    assert [a["id"] for a in held] == [mine["id"]]
    assert (await client.get("/api/v1/assets", headers=bearer(token))).status_code == 403


async def test_demoted_technician_loses_write_access_immediately(
    client: httpx.AsyncClient, admin: str, tenant: TenantFixture
) -> None:
    token, user_id = await user_token(client, admin, tenant, "technician")
    assert (await create_asset(client, token)).status_code == 201
    got = await client.get(f"/api/v1/users/{user_id}", headers=bearer(admin))
    await client.patch(
        f"/api/v1/users/{user_id}",
        headers={**bearer(admin), **if_match(got.json()["version"])},
        json={"role": "requester"},
    )
    assert (await create_asset(client, token)).status_code == 401  # token_version bumped


async def test_assets_are_invisible_across_tenants(
    client: httpx.AsyncClient,
    admin: str,
    integration_settings: Callable[..., Settings],
) -> None:
    asset = await new_asset(client, admin)
    other = await make_tenant(integration_settings(), "assets-other")
    other_admin = await admin_token(client, other)
    assert (
        await client.get(f"/api/v1/assets/{asset['id']}", headers=bearer(other_admin))
    ).status_code == 404
    listing = (await client.get("/api/v1/assets", headers=bearer(other_admin))).json()
    assert listing["items"] == []
    patched = await client.patch(
        f"/api/v1/assets/{asset['id']}",
        headers={**bearer(other_admin), **if_match(1)},
        json={"name": "x"},
    )
    assert patched.status_code == 404
    moved = await transition(client, other_admin, asset, "in_stock")
    assert moved.status_code == 404
    # The same tag is free in another tenant.
    assert (await create_asset(client, other_admin, tag=str(asset["tag"]))).status_code == 201


async def test_list_filters_and_keyset_pagination_with_tamper_check(
    client: httpx.AsyncClient, admin: str
) -> None:
    ids = [(await new_asset(client, admin, type="peripheral"))["id"] for _ in range(5)]
    await transition(client, admin, {"id": ids[0], "version": 1}, "in_stock")
    seen: list[object] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2, "type": "peripheral"}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get("/api/v1/assets", headers=bearer(admin), params=params)).json()
        seen += [a["id"] for a in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == ids
    first = (
        await client.get(
            "/api/v1/assets", headers=bearer(admin), params={"limit": 1, "type": "peripheral"}
        )
    ).json()
    reused = await client.get(
        "/api/v1/assets",
        headers=bearer(admin),
        params={"limit": 1, "type": "laptop", "cursor": first["next_cursor"]},
    )
    assert reused.status_code == 400
    in_stock_only = (
        await client.get(
            "/api/v1/assets",
            headers=bearer(admin),
            params={"state": "in_stock", "type": "peripheral"},
        )
    ).json()["items"]
    assert [a["id"] for a in in_stock_only] == [ids[0]]
    assert (
        await client.get("/api/v1/assets?state=bogus", headers=bearer(admin))
    ).status_code == 422
