"""Reports: correct numbers, tenant isolation, role limits, caching headers."""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow.modules.reporting.api import book_value, months_elapsed
from assetflow.platform.config import Settings
from tests.integration.helpers import (
    TenantFixture,
    admin_token,
    bearer,
    create_asset,
    make_tenant,
    transition,
    user_token,
)
from tests.integration.test_tickets_api import advance, open_ticket

pytestmark = pytest.mark.integration


@pytest.fixture
async def owner(owner_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def tenant(integration_settings: Callable[..., Settings]) -> TenantFixture:
    return await make_tenant(integration_settings(), "reports")


async def get(client: httpx.AsyncClient, token: str, path: str) -> httpx.Response:
    return await client.get(f"/api/v1/reports/{path}", headers=bearer(token))


async def test_asset_counts_and_utilisation(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    _, holder_id = await user_token(client, admin, tenant, "requester")
    for _ in range(3):
        asset = (await create_asset(client, admin)).json()
        stocked = (await transition(client, admin, asset, "in_stock")).json()
        last = stocked
    await client.post(
        f"/api/v1/assets/{last['id']}/assignments",
        headers={**bearer(admin), "If-Match": f'"v{last["version"]}"'},
        json={"user_id": holder_id},
    )
    counts = (await get(client, admin, "asset-state-counts")).json()
    by_state = {(c["type"], c["state"]): c["count"] for c in counts}
    assert by_state[("laptop", "in_stock")] == 2
    assert by_state[("laptop", "assigned")] == 1
    [row] = [r for r in (await get(client, admin, "utilisation")).json() if r["type"] == "laptop"]
    assert (row["assigned"], row["available"], row["utilisation"]) == (1, 2, 0.3333)


async def test_ticket_volume_sla_and_mttr(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    admin = await admin_token(client, tenant)
    tech, _ = await user_token(client, admin, tenant, "technician")
    req, _ = await user_token(client, admin, tenant, "requester")
    done = await advance(
        client, tech, await open_ticket(client, req), "triaged", "in_progress", "resolved"
    )
    await open_ticket(client, req)
    today = datetime.now(UTC).date().isoformat()
    volume = (await get(client, admin, f"ticket-volume?from={today}&to={today}")).json()
    assert volume == [{"day": today, "created": 2, "resolved": 1}]
    mttr = (await get(client, admin, "mttr")).json()
    [medium] = [r for r in mttr if r["priority"] == "medium"]
    assert medium["resolved"] == 1
    assert medium["wall_clock_seconds"] >= 0
    assert medium["business_seconds"] is not None
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE sla_clocks SET breached_at = now() "
                "WHERE ticket_id = :t AND target = 'resolution'"
            ),
            {"t": done["id"]},
        )
    sla = (await get(client, admin, "sla")).json()
    [resolution] = [r for r in sla if r["priority"] == "medium" and r["target"] == "resolution"]
    assert resolution["breached"] == 1
    assert resolution["breach_rate"] == 1.0
    assert 0 < resolution["total"] <= 2


async def test_volume_rejects_bad_ranges(client: httpx.AsyncClient, tenant: TenantFixture) -> None:
    admin = await admin_token(client, tenant)
    for query in ("from=2026-02-01&to=2026-01-01", "from=2020-01-01&to=2026-01-01", "x=1"):
        assert (await get(client, admin, f"ticket-volume?{query}")).status_code == 422, query


async def test_depreciation_matches_the_python_reference(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    admin = await admin_token(client, tenant)
    cases = [
        (date(2025, 1, 31), "1200.00", "100.00", 36),
        (date(2024, 2, 29), "999.99", "0.00", 12),
        (date(2026, 9, 1), "500.00", "50.00", 24),
        (date(2020, 1, 1), "3000.00", "300.00", 24),
    ]
    for i, (purchased, cost, salvage, life) in enumerate(cases):
        created = await create_asset(
            client,
            admin,
            type="peripheral",
            purchase_date=purchased.isoformat(),
            purchase_cost=cost,
            salvage_value=salvage,
            useful_life_months=life,
            warranty_end=None,
            tag=f"DEP-{i}-{uuid.uuid4().hex[:6]}",
        )
        assert created.status_code == 201, created.text
    as_of = date(2026, 7, 14)
    body = (await get(client, admin, f"depreciation?as_of={as_of.isoformat()}")).json()
    [row] = [r for r in body["rows"] if r["type"] == "peripheral"]
    expected = sum(
        (
            book_value(Decimal(c), Decimal(s), life, months_elapsed(p, as_of))
            for p, c, s, life in cases
            if p <= as_of
        ),
        Decimal(0),
    )
    assert Decimal(row["book_value"]) == expected
    assert Decimal(row["cost"]) - Decimal(row["accumulated"]) == expected
    assert row["assets"] == 3  # the 2026-09-01 asset is bought after as_of and is excluded
    assert Decimal(body["total_book_value"]) == expected


async def test_warranty_forecast_buckets_by_month(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    for warranty in ("2026-01-10", "2026-08-05", "2026-08-20", "2027-03-01", "2030-01-01"):
        created = await create_asset(client, admin, warranty_end=warranty, type="peripheral")
        assert created.status_code == 201, created.text
    body = (await get(client, admin, "warranty-forecast?as_of=2026-07-01&months=12")).json()
    assert body["expired"] == 1
    assert body["upcoming"] == [
        {"month": "2026-08-01", "count": 2},
        {"month": "2027-03-01", "count": 1},
    ]
    assert (await get(client, admin, "warranty-forecast?months=99")).status_code == 422


async def test_reports_are_tenant_scoped(
    client: httpx.AsyncClient,
    tenant: TenantFixture,
    integration_settings: Callable[..., Settings],
) -> None:
    admin = await admin_token(client, tenant)
    await create_asset(client, admin, type="peripheral")
    other = await admin_token(client, await make_tenant(integration_settings(), "reports-other"))
    counts = (await get(client, other, "asset-state-counts")).json()
    assert all(c["type"] != "peripheral" for c in counts)
    assert (await get(client, other, "depreciation")).json()["rows"] == []


async def test_responses_are_cacheable_with_etag(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    first = await get(client, admin, "asset-state-counts")
    assert first.headers["Cache-Control"] == "private, max-age=30"
    again = await client.get(
        "/api/v1/reports/asset-state-counts",
        headers={**bearer(admin), "If-None-Match": first.headers["ETag"]},
    )
    assert again.status_code == 304
    assert again.content == b""


async def test_finance_report_is_closed_to_technicians_but_open_to_auditors(
    client: httpx.AsyncClient, tenant: TenantFixture
) -> None:
    admin = await admin_token(client, tenant)
    tech, _ = await user_token(client, admin, tenant, "technician")
    auditor, _ = await user_token(client, admin, tenant, "auditor")
    assert (await get(client, tech, "depreciation")).status_code == 403
    assert (await get(client, auditor, "depreciation")).status_code == 200
    assert (await get(client, tech, "utilisation")).status_code == 200


async def test_clock_priority_copy_follows_the_ticket(
    client: httpx.AsyncClient, tenant: TenantFixture, owner: AsyncEngine
) -> None:
    admin = await admin_token(client, tenant)
    req, _ = await user_token(client, admin, tenant, "requester")
    ticket = await open_ticket(client, req)
    async with owner.connect() as conn:
        first = (
            await conn.execute(
                text("SELECT DISTINCT ticket_priority::text FROM sla_clocks WHERE ticket_id = :t"),
                {"t": ticket["id"]},
            )
        ).all()
    assert [r[0] for r in first] == ["medium"]
    changed = await client.patch(
        f"/api/v1/tickets/{ticket['id']}",
        headers={**bearer(admin), "If-Match": f'"v{ticket["version"]}"'},
        json={"priority": "critical"},
    )
    assert changed.status_code == 200, changed.text
    async with owner.connect() as conn:
        after = (
            await conn.execute(
                text("SELECT DISTINCT ticket_priority::text FROM sla_clocks WHERE ticket_id = :t"),
                {"t": ticket["id"]},
            )
        ).all()
    assert [r[0] for r in after] == ["critical"]
