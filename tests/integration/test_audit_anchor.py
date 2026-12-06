"""Audit anchors: a copy of the newest chain link kept outside the database.

The hash chain alone cannot catch someone with full database access who rewrites an entry and then
recomputes every hash after it: the result is a perfectly valid chain. An anchor saved earlier
(a log line, a file, another system) still carries the old hash, so the rewrite shows.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow import cli, worker
from assetflow.container import Container, build_container
from assetflow.modules.audit.chain import genesis_hash, row_hash
from assetflow.platform.config import Settings
from assetflow.platform.resources import build_resources, close_resources
from tests.integration.helpers import TenantFixture, admin_token, create_asset, make_tenant

pytestmark = pytest.mark.integration


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "anchor")


@pytest.fixture
async def owner(owner_url: str, migrated_db: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def box(integration_settings: Callable[..., Settings]) -> AsyncIterator[Container]:
    settings = integration_settings()
    resources = build_resources(settings)
    yield build_container(settings, resources)
    await close_resources(resources)


async def grow(client: httpx.AsyncClient, tenant: TenantFixture, n: int) -> None:
    token = await admin_token(client, tenant)
    for _ in range(n):
        await create_asset(client, token)


async def rewrite_chain_from(owner: AsyncEngine, tenant_id: UUID, from_seq: int) -> None:
    """What an attacker with the owner role can do: forge an entry and re-chain everything after."""
    async with owner.begin() as conn:
        await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
        await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_before_insert"))
        rows = (
            await conn.execute(
                text(
                    "SELECT seq, actor_id, action, resource_type, resource_id, details::text AS d, "
                    "(extract(epoch from occurred_at) * 1000000)::bigint AS us, prev_hash "
                    "FROM audit_log WHERE tenant_id = :t AND seq >= :s ORDER BY seq"
                ),
                {"t": tenant_id, "s": from_seq},
            )
        ).all()
        prev = (
            genesis_hash(tenant_id)
            if from_seq == 1
            else bytes(
                (
                    await conn.execute(
                        text("SELECT row_hash FROM audit_log WHERE tenant_id=:t AND seq=:s"),
                        {"t": tenant_id, "s": from_seq - 1},
                    )
                ).scalar_one()
            )
        )
        for i, row in enumerate(rows):
            details = '{"forged": true}' if i == 0 else row.d
            digest = row_hash(
                prev,
                tenant_id=tenant_id,
                seq=row.seq,
                occurred_us=row.us,
                actor_id=row.actor_id,
                action=row.action,
                resource_type=row.resource_type,
                resource_id=row.resource_id,
                details_text=details if i else json.dumps(json.loads(details)),
            )
            await conn.execute(
                text(
                    "UPDATE audit_log SET details = CAST(:d AS jsonb), prev_hash = :p, "
                    "row_hash = :h WHERE tenant_id = :t AND seq = :s"
                ),
                {"d": details, "p": prev, "h": digest, "t": tenant_id, "s": row.seq},
            )
            prev = digest
        await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete"))
        await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_before_insert"))


async def test_anchor_matches_and_survives_new_entries(
    client: httpx.AsyncClient, tenant: TenantFixture, box: Container
) -> None:
    await grow(client, tenant, 2)
    anchor = await box.audit.anchor(tenant.tenant_id)
    assert anchor is not None and anchor.seq == 2
    assert len(anchor.row_hash) == 64
    assert (await box.audit.check_anchor(tenant.tenant_id, anchor.seq, anchor.row_hash)).ok

    await grow(client, tenant, 2)  # the log keeps growing: an old anchor stays valid
    assert (await box.audit.check_anchor(tenant.tenant_id, anchor.seq, anchor.row_hash)).ok
    newer = await box.audit.anchor(tenant.tenant_id)
    assert newer is not None and newer.seq > anchor.seq


async def test_a_tenant_without_entries_has_no_anchor_and_all_tenants_are_visited(
    client: httpx.AsyncClient, tenant: TenantFixture, box: Container
) -> None:
    await grow(client, tenant, 1)
    other = await make_tenant(box.settings, "anchor-other")
    ids = await box.audit.tenant_ids()
    assert tenant.tenant_id in ids and other.tenant_id in ids
    anchored = {a.tenant_id for a in await box.audit.anchors()}
    assert tenant.tenant_id in anchored


async def test_a_consistent_rewrite_passes_verification_but_not_the_anchor(
    client: httpx.AsyncClient, tenant: TenantFixture, box: Container, owner: AsyncEngine
) -> None:
    await grow(client, tenant, 3)
    anchor = await box.audit.anchor(tenant.tenant_id)
    assert anchor is not None
    await rewrite_chain_from(owner, tenant.tenant_id, from_seq=2)

    assert (await box.audit.verify(tenant.tenant_id)).ok  # the forged chain is self-consistent
    check = await box.audit.check_anchor(tenant.tenant_id, anchor.seq, anchor.row_hash)
    assert not check.ok and check.reason == "anchored entry was rewritten"


async def test_truncation_after_the_anchor_is_caught(
    client: httpx.AsyncClient, tenant: TenantFixture, box: Container, owner: AsyncEngine
) -> None:
    await grow(client, tenant, 3)
    anchor = await box.audit.anchor(tenant.tenant_id)
    assert anchor is not None
    async with owner.begin() as conn:
        await conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
        await conn.execute(
            text("DELETE FROM audit_log WHERE tenant_id = :t AND seq >= :s"),
            {"t": tenant.tenant_id, "s": anchor.seq},
        )
        await conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete"))
    check = await box.audit.check_anchor(tenant.tenant_id, anchor.seq, anchor.row_hash)
    assert not check.ok and check.reason == "anchored entry is missing (log truncated)"


async def test_cli_exports_and_checks_anchors(  # noqa: PLR0917
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
    owner: AsyncEngine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = integration_settings()
    await grow(client, tenant, 2)
    saved = tmp_path / "anchors.jsonl"
    assert await asyncio.to_thread(cli._audit_anchor, settings, saved) == 0
    mine = [
        json.loads(line)
        for line in saved.read_text(encoding="utf-8").splitlines()
        if json.loads(line)["tenant_id"] == str(tenant.tenant_id)
    ]
    assert len(mine) == 1 and set(mine[0]) == {
        "tenant_id",
        "seq",
        "row_hash",
        "entry_at",
        "anchored_at",
    }
    # The shared test database holds tenants other tests tampered with on purpose: check only ours.
    ours = tmp_path / "ours.jsonl"
    ours.write_text(json.dumps(mine[0]) + "\n", encoding="utf-8")
    capsys.readouterr()
    assert await asyncio.to_thread(cli._audit_check, settings, ours) == 0
    assert "ok" in capsys.readouterr().out

    await rewrite_chain_from(owner, tenant.tenant_id, from_seq=2)
    assert await asyncio.to_thread(cli._audit_check, settings, ours) == 1
    assert "FAILED: anchored entry was rewritten" in capsys.readouterr().out


async def test_the_worker_logs_anchors(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    box: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Recorder:
        def __init__(self) -> None:
            self.events: list[tuple[str, dict[str, object]]] = []

        def info(self, event: str, **fields: object) -> None:
            self.events.append((event, fields))

    recorder = Recorder()
    monkeypatch.setattr(worker, "log", recorder)
    await grow(client, tenant, 1)
    worker._container = box
    try:
        count = await worker.anchor_once()
    finally:
        worker._container = None
    mine = [
        f
        for e, f in recorder.events
        if e == "audit_anchor" and f["tenant_id"] == str(tenant.tenant_id)
    ]
    assert count >= 1 and len(mine) == 1
    anchor = await box.audit.anchor(tenant.tenant_id)
    assert anchor is not None and mine[0]["row_hash"] == anchor.row_hash
