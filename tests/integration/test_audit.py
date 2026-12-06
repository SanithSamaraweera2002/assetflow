"""Audit log: written atomically with the change, append-only, hash-chained, tamper-evident."""

import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow.modules.audit.chain import genesis_hash, row_hash
from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    asset_payload,
    bearer,
    create_asset,
    make_tenant,
    transition,
    user_token,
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
    return await make_tenant(integration_settings(), "audit")


async def entries(client: httpx.AsyncClient, token: str, **params: Any) -> list[dict[str, object]]:
    response = await client.get(
        "/api/v1/audit", headers=bearer(token), params={"sort": "seq", "limit": 200, **params}
    )
    assert response.status_code == 200, response.text
    items: list[dict[str, object]] = response.json()["items"]
    return items


async def verify(client: httpx.AsyncClient, token: str) -> dict[str, object]:
    response = await client.get("/api/v1/audit/verify", headers=bearer(token))
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def test_golden_vector_pins_the_canonical_form() -> None:
    tenant = uuid.UUID("00000000-0000-0000-0000-000000000001")
    prev = genesis_hash(tenant)
    assert prev == hashlib.sha256(f"assetflow-genesis|{tenant}".encode()).digest()
    digest = row_hash(
        prev,
        tenant_id=tenant,
        seq=1,
        occurred_us=1_700_000_000_000_000,
        actor_id=None,
        action="asset.created",
        resource_type="asset",
        resource_id="r1",
        details_text='{"a": 1}',
    )
    canonical = (
        '00000000-0000-0000-0000-000000000001|1|1700000000000000||asset.created|asset|r1|{"a": 1}'
    )
    assert digest == hashlib.sha256(prev + canonical.encode()).digest()
    assert digest.hex() == "c0470e3007d6210ed816dc4fc283dc6e7861aa4485251117c1c9f9aeda727c35"


async def test_changes_are_audited_in_order_and_the_chain_verifies(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    asset = (await create_asset(client, token)).json()
    moved = (await transition(client, token, asset, "in_stock")).json()
    await transition(client, token, moved, "in_repair")

    items = await entries(client, token, resource_type="asset", resource_id=asset["id"])
    assert [i["action"] for i in items] == [
        "asset.created",
        "asset.transitioned",
        "asset.transitioned",
    ]
    assert [int(str(i["seq"])) for i in items] == sorted(int(str(i["seq"])) for i in items)
    last = items[-1]
    assert last["details"] == {"from": "in_stock", "to": "in_repair", "reason": None}
    assert last["actor_id"] == str(tenant.admin_id)

    result = await verify(client, token)
    assert result["ok"] is True
    assert int(str(result["checked"])) >= 3


async def test_rejected_commands_leave_no_audit_trace(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    before = len(await entries(client, token))
    asset = (await create_asset(client, token)).json()
    illegal = await transition(client, token, asset, "disposed")
    assert illegal.status_code == 409
    after = await entries(client, token)
    assert len(after) == before + 1  # only the creation


async def test_chain_has_no_gaps_under_concurrent_writers(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    responses = await asyncio.gather(
        *(
            client.post("/api/v1/assets", headers=bearer(token), json=asset_payload())
            for _ in range(25)
        )
    )
    assert {r.status_code for r in responses} == {201}
    seqs = [int(str(i["seq"])) for i in await entries(client, token)]
    assert seqs == list(range(1, len(seqs) + 1))
    assert (await verify(client, token))["ok"] is True


async def test_app_role_cannot_rewrite_or_remove_audit_rows(
    client: httpx.AsyncClient, tenant: TenantFixture, app_engine: AsyncEngine
) -> None:
    token = await admin_token(client, tenant)
    await create_asset(client, token)
    for statement in (
        "UPDATE audit_log SET action = 'x'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_engine.begin() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id', :t, true)"),
                    {"t": str(tenant.tenant_id)},
                )
                await conn.execute(text(statement))


async def test_even_the_owner_cannot_rewrite_rows_without_disabling_the_trigger(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    token = await admin_token(client, tenant)
    await create_asset(client, token)
    for statement in (
        "UPDATE audit_log SET action = 'x'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            async with owner.begin() as conn:
                await conn.execute(text(statement))


async def test_a_privileged_tamperer_is_detected_by_verification(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    token = await admin_token(client, tenant)
    for _ in range(3):
        await create_asset(client, token)
    seqs = [int(str(i["seq"])) for i in await entries(client, token)]
    target = seqs[1]
    async with owner.begin() as conn:
        await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
        await conn.execute(
            text(
                'UPDATE audit_log SET details = \'{"tag": "forged"}\'::jsonb '
                "WHERE tenant_id = :t AND seq = :s"
            ),
            {"t": tenant.tenant_id, "s": target},
        )
        await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete"))
    result = await verify(client, token)
    assert result["ok"] is False
    assert result["first_broken_seq"] == target
    assert result["reason"] == "row_hash does not match the row contents"


async def test_deleting_a_row_is_detected_as_a_gap(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    token = await admin_token(client, tenant)
    for _ in range(3):
        await create_asset(client, token)
    seqs = [int(str(i["seq"])) for i in await entries(client, token)]
    async with owner.begin() as conn:
        await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
        await conn.execute(
            text("DELETE FROM audit_log WHERE tenant_id = :t AND seq = :s"),
            {"t": tenant.tenant_id, "s": seqs[1]},
        )
        await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete"))
    result = await verify(client, token)
    assert result["ok"] is False
    assert result["first_broken_seq"] == seqs[2]
    assert result["reason"] == "gap in sequence"


async def test_chains_are_per_tenant(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
) -> None:
    other = await make_tenant(integration_settings(), "audit-other")
    mine = await admin_token(client, tenant)
    theirs = await admin_token(client, other)
    await create_asset(client, mine)
    await create_asset(client, theirs)
    assert {i["resource_type"] for i in await entries(client, mine)} == {"asset"}
    a, b = await entries(client, mine), await entries(client, theirs)
    assert a[0]["seq"] == b[0]["seq"] == 1
    assert (await verify(client, mine))["ok"] is True
    assert (await verify(client, theirs))["ok"] is True


async def test_only_admin_and_auditor_may_read_the_trail(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    for role, expected in (("auditor", 200), ("technician", 403), ("requester", 403)):
        token, _ = await user_token(client, admin, tenant, role)
        assert (await client.get("/api/v1/audit", headers=bearer(token))).status_code == expected
        assert (
            await client.get("/api/v1/audit/verify", headers=bearer(token))
        ).status_code == expected


async def test_pagination_walks_the_whole_trail_and_rejects_forged_cursors(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    for _ in range(5):
        await create_asset(client, token)
    seen: list[int] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2, "sort": "seq"}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get("/api/v1/audit", headers=bearer(token), params=params)).json()
        seen += [i["seq"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == list(range(1, len(seen) + 1))
    forged = await client.get("/api/v1/audit", headers=bearer(token), params={"cursor": "x.y"})
    assert forged.status_code == 400


async def test_occurred_at_is_assigned_by_the_database(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    token = await admin_token(client, tenant)
    before = datetime.now(UTC)
    await create_asset(client, token)
    newest = (await entries(client, token, sort="-seq", limit=1))[0]
    stamp = datetime.fromisoformat(str(newest["occurred_at"]))
    assert abs((stamp - before).total_seconds()) < 30
    assert json.dumps(newest["details"])
