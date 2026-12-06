"""Measure the main list and report queries on a large synthetic dataset, with EXPLAIN plans.

Creates a throwaway database `af_perf` on the server named by AF_MIGRATION_DATABASE_URL (owner
role), migrates it, fills one tenant with synthetic rows, runs the real service calls as the
restricted app role, prints timings and the plan of every SELECT they issue, then drops it.

    python scripts/perf_explain.py [--tickets 100000] [--keep]
"""

import argparse
import asyncio
import os
import statistics
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

import asyncpg
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from assetflow.api.reports import render
from assetflow.container import build_container
from assetflow.modules.identity.api import PasswordService
from assetflow.modules.identity.provisioning import provision_tenant
from assetflow.platform.config import load_settings
from assetflow.platform.principal import Principal, Role
from assetflow.platform.resources import build_resources, close_resources

DB = "af_perf"


def with_db(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


def plain(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def seed(owner_url: str, tenant_id: UUID, admin_id: UUID, n_tickets: int) -> None:
    engine = create_async_engine(owner_url)
    async with engine.begin() as c:
        await c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        await c.execute(
            text(
                "INSERT INTO users (tenant_id, email, password_hash, display_name, role) "
                "SELECT :t, 'u' || g || '@perf.test', 'x', 'User ' || g, "
                "(CASE WHEN g <= 15 THEN 'technician' ELSE 'requester' END)::user_role "
                "FROM generate_series(1, 215) g"
            ),
            {"t": tenant_id},
        )
        await c.execute(
            text(
                "INSERT INTO assets (tenant_id, type, tag, name, purchase_date, "
                "purchase_cost, useful_life_months, warranty_end) "
                "SELECT :t, 'laptop', 'PF-' || g, 'Laptop ' || g, "
                "date '2026-12-06' - (g % 1500), 1000 + g % 900, 36, "
                "date '2026-12-06' + (g % 900 - 200) FROM generate_series(1, :n) g"
            ),
            {"t": tenant_id, "n": max(n_tickets // 3, 1000)},
        )
        await c.execute(
            text(
                "INSERT INTO tickets (tenant_id, number, requester_id, title, description, "
                "category, priority, created_at, updated_at) "
                "SELECT :t, g, (SELECT id FROM users WHERE role = 'requester' "
                "ORDER BY id OFFSET (g % 200) LIMIT 1), 'Ticket ' || g, 'Synthetic ' || g, "
                "(ARRAY['hardware','software','access','network','other'])[1 + g % 5]"
                "::ticket_category, (ARRAY['critical','high','medium','low','medium'])[1 + g % 5]"
                "::ticket_priority, now() - (g || ' minutes')::interval, now() "
                "FROM generate_series(1, :n) g"
            ),
            {"t": tenant_id, "n": n_tickets},
        )
        # Seeded numbers are 1..n: move the counter past them so real tickets do not collide.
        await c.execute(
            text(
                "INSERT INTO ticket_counters (tenant_id, last_number) VALUES (:t, :n) "
                "ON CONFLICT (tenant_id) DO UPDATE SET last_number = :n"
            ),
            {"t": tenant_id, "n": n_tickets},
        )
    async with engine.begin() as c:
        await c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
        await c.execute(text("UPDATE assets SET state = 'in_stock' WHERE id::text > '4'"))
        await c.execute(
            text("UPDATE assets SET state = 'in_repair' WHERE state = 'in_stock' AND tag < 'PF-3'")
        )
        await c.execute(
            text("UPDATE assets SET state = 'retired' WHERE state = 'in_stock' AND tag > 'PF-8'")
        )
        for step, frac in (
            ("triaged", 0.8),
            ("in_progress", 0.7),
            ("resolved", 0.6),
            ("closed", 0.5),
        ):
            prev = {"triaged": "new", "in_progress": "triaged", "resolved": "in_progress"}.get(
                step, "resolved"
            )
            extra = {
                "in_progress": ", assignee_id = (SELECT id FROM users WHERE role = 'technician' "
                "ORDER BY id OFFSET (number % 15) LIMIT 1)",
                "resolved": ", resolved_at = created_at + interval '3 hours'",
                "closed": ", closed_at = created_at + interval '1 day'",
            }.get(step, "")
            await c.execute(
                text(
                    f"UPDATE tickets SET state = '{step}'{extra} "  # noqa: S608
                    f"WHERE state = '{prev}' AND (number % 100) < {int(frac * 100)}"
                )
            )
        await c.execute(
            text(
                "INSERT INTO sla_clocks (tenant_id, ticket_id, target, state, target_seconds, "
                "remaining_seconds, breached_at) SELECT :t, id, tg::sla_target, 'stopped', "
                "3600, 1200, CASE WHEN number % 17 = 0 THEN now() END FROM tickets, "
                "unnest(ARRAY['response','resolution']) tg WHERE state IN ('resolved','closed')"
            ),
            {"t": tenant_id},
        )
        await c.execute(
            text(
                "INSERT INTO audit_log (tenant_id, actor_id, action, resource_type, resource_id) "
                "SELECT :t, :a, 'ticket.created', 'ticket', g::text "
                "FROM generate_series(1, :n) g"
            ),
            {"t": tenant_id, "a": admin_id, "n": n_tickets},
        )
        await c.execute(
            text(
                "INSERT INTO notifications (tenant_id, user_id, event_id, kind, message) "
                "SELECT :t, :u, uuidv7(), 'ticket.created', 'n' FROM generate_series(1, 50000)"
            ),
            {"t": tenant_id, "u": admin_id},
        )
    await engine.dispose()


async def main(n_tickets: int, keep: bool, seed_only: bool = False) -> None:
    owner_url = os.environ["AF_MIGRATION_DATABASE_URL"]
    app_url = os.environ["AF_DATABASE_URL"]
    admin_conn = await asyncpg.connect(plain(with_db(owner_url, "postgres")))
    await admin_conn.execute(f"DROP DATABASE IF EXISTS {DB}")
    await admin_conn.execute(f"CREATE DATABASE {DB}")
    perf_owner, perf_app = with_db(owner_url, DB), with_db(app_url, DB)
    try:
        env = {**os.environ, "AF_MIGRATION_DATABASE_URL": perf_owner, "AF_DATABASE_URL": perf_app}
        subprocess.run(
            [sys.executable, "-m", "assetflow.cli", "db-prepare"],
            env=env,
            check=True,
            capture_output=True,
        )
        os.environ.update(AF_MIGRATION_DATABASE_URL=perf_owner, AF_DATABASE_URL=perf_app)
        settings = load_settings()
        owner_engine = create_async_engine(perf_owner)
        tenant_id, admin_id = await provision_tenant(
            owner_engine,
            PasswordService(time_cost=1, memory_kib=1024, parallelism=1, concurrency=1),
            slug="perf",
            name="Perf",
            admin_email="admin@perf.test",
            admin_password="x" * 14,
        )
        await owner_engine.dispose()
        t0 = time.perf_counter()
        await seed(perf_owner, tenant_id, admin_id, n_tickets)
        print(f"seeded {n_tickets} tickets in {time.perf_counter() - t0:.0f}s\n")
        if seed_only:
            return

        resources = build_resources(settings)
        box = build_container(settings, resources)
        captured: list[tuple[str, tuple[Any, ...]]] = []

        @event.listens_for(resources.engine.sync_engine, "before_cursor_execute")
        def capture(_c: Any, _cur: Any, statement: str, parameters: Any, *_: Any) -> None:
            if (
                statement.lstrip().upper().startswith(("SELECT", "WITH"))
                and "set_config" not in statement
            ):
                captured.append((statement, tuple(parameters)))

        admin = Principal(admin_id, tenant_id, Role.ADMIN, 1)
        today = __import__("datetime").date.today()
        cases = {
            "tickets: first page": lambda: box.tickets.list_tickets(
                admin,
                descending=True,
                cursor=None,
                limit=50,
                assignee_id=None,
                state=None,
                priority=None,
                category=None,
            ),
            "tickets: state=in_progress": lambda: box.tickets.list_tickets(
                admin,
                descending=True,
                cursor=None,
                limit=50,
                assignee_id=None,
                state=__import__(
                    "assetflow.modules.tickets.api", fromlist=["TicketState"]
                ).TicketState.IN_PROGRESS,
                priority=None,
                category=None,
            ),
            "assets: first page": lambda: box.assets.list_assets(
                tenant_id, descending=False, cursor=None, limit=50, state=None, type_=None
            ),
            "audit: latest page": lambda: box.audit.list(
                tenant_id,
                descending=True,
                cursor=None,
                limit=50,
                resource_type=None,
                resource_id=None,
            ),
            "audit: verify chain": lambda: box.audit.verify(tenant_id),
            "report: asset state counts": lambda: box.reports.asset_state_counts(tenant_id),
            "report: ticket volume 90d": lambda: box.reports.ticket_volume(
                tenant_id, today.replace(year=today.year - 1), today
            ),
            "report: sla": lambda: box.reports.sla(tenant_id),
            "report: mttr": lambda: box.reports.mttr(tenant_id),
            "report: depreciation": lambda: box.reports.depreciation(tenant_id, today),
            "report: warranty forecast": lambda: box.reports.warranty_forecast(
                tenant_id, today, 12
            ),
            "notifications: first page": lambda: box.notifications.list(
                tenant_id, admin_id, unread_only=True, cursor=None, limit=50
            ),
        }

        async def cached(name: str, params: dict[str, Any], compute: Any) -> bytes:
            async def body() -> bytes:
                return render(await compute())

            return await box.report_cache.get_or_compute(tenant_id, name, params, body)

        cases["report (cached hit): ticket volume 90d"] = lambda: cached(
            "ticket-volume",
            {"bench": 1},
            lambda: box.reports.ticket_volume(tenant_id, today.replace(year=today.year - 1), today),
        )
        cases["report (cached hit): sla"] = lambda: cached(
            "sla", {"bench": 1}, lambda: box.reports.sla(tenant_id)
        )
        owner_conn = await asyncpg.connect(plain(perf_owner))
        await owner_conn.execute("ANALYZE")  # the owner seeded: only it can refresh every table
        await owner_conn.close()
        conn = await asyncpg.connect(plain(perf_app))
        for name, call in cases.items():
            slow = "verify" in name
            if not slow:
                await call()  # warm up
            times = []
            for _ in range(1 if slow else 15):
                captured.clear()
                t = time.perf_counter()
                await call()
                times.append((time.perf_counter() - t) * 1000)
            queries = list(captured)
            print(
                f"## {name}: p50 {statistics.median(times):.1f} ms, "
                f"max {max(times):.1f} ms ({len(queries)} SELECTs)"
            )
            for statement, params in queries:
                tx = conn.transaction()
                await tx.start()
                try:
                    await conn.execute(
                        "SELECT set_config('app.tenant_id', $1, true)", str(tenant_id)
                    )
                    plan = await conn.fetch(
                        "EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, TIMING OFF) " + statement, *params
                    )
                    print("\n".join("    " + r[0] for r in plan[:40]))
                except Exception as exc:  # report, never hide
                    print(f"    (explain failed: {type(exc).__name__}: {str(exc)[:100]})")
                finally:
                    await tx.rollback()
            print()
        await conn.close()
        await close_resources(resources)
    finally:
        if not keep:
            await admin_conn.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        await admin_conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tickets", type=int, default=100_000)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument(
        "--seed-only", action="store_true", help="seed af_perf, keep it, skip the measurements"
    )
    args = parser.parse_args()
    asyncio.run(main(args.tickets, args.keep or args.seed_only, args.seed_only))
