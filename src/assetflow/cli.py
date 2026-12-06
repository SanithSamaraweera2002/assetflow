"""Operator commands: database bootstrap/migrate and tenant provisioning (owner role only)."""

import argparse
import asyncio
import getpass
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import create_async_engine

from assetflow.container import build_container
from assetflow.modules.identity.api import PasswordService, provision_tenant
from assetflow.platform.config import Settings, load_settings
from assetflow.platform.db import migrate
from assetflow.platform.db.bootstrap import bootstrap_app_role
from assetflow.platform.resources import build_resources, close_resources


def _owner_url(settings: Settings) -> str:
    if settings.migration_database_url is None:
        raise SystemExit("AF_MIGRATION_DATABASE_URL (owner role) is required for this command")
    return settings.migration_database_url.get_secret_value()


def _db_prepare(settings: Settings) -> None:
    owner_url = _owner_url(settings)
    asyncio.run(bootstrap_app_role(owner_url, settings.database_url.get_secret_value()))
    migrate.upgrade(owner_url)
    print("database ready")  # noqa: T201


def _tenant_create(settings: Settings, slug: str, name: str, email: str) -> None:
    password = os.environ.get("AF_ADMIN_PASSWORD") or getpass.getpass("Admin password: ")

    async def run() -> None:
        engine = create_async_engine(_owner_url(settings))
        passwords = PasswordService(
            time_cost=settings.argon2_time_cost,
            memory_kib=settings.argon2_memory_kib,
            parallelism=settings.argon2_parallelism,
            concurrency=settings.hash_concurrency,
        )
        try:
            tenant_id, _ = await provision_tenant(
                engine, passwords, slug=slug, name=name, admin_email=email, admin_password=password
            )
        finally:
            await engine.dispose()
        print(f"tenant {slug} created ({tenant_id})")  # noqa: T201

    asyncio.run(run())


def _audit_anchor(settings: Settings, out: Path | None) -> int:
    """Print the newest chain link of every tenant as JSON lines; keep them off this database."""

    async def run() -> list[dict[str, object]]:
        resources = build_resources(settings)
        try:
            audit = build_container(settings, resources).audit
            stamp = datetime.now(UTC).isoformat()
            return [
                {
                    "tenant_id": str(a.tenant_id),
                    "seq": a.seq,
                    "row_hash": a.row_hash,
                    "entry_at": a.occurred_at.isoformat(),
                    "anchored_at": stamp,
                }
                for a in await audit.anchors()
            ]
        finally:
            await close_resources(resources)

    lines = [json.dumps(a, sort_keys=True) for a in asyncio.run(run())]
    if out is not None:
        with out.open("a", encoding="utf-8") as handle:
            handle.write("".join(f"{line}\n" for line in lines))
    for line in lines:
        print(line)  # noqa: T201
    return 0


def _audit_check(settings: Settings, source: Path) -> int:
    """Compare saved anchors with the live chain. Exit 1 if any anchor no longer matches."""
    anchors = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line]

    async def run() -> int:
        resources = build_resources(settings)
        failures = 0
        try:
            audit = build_container(settings, resources).audit
            for a in anchors:
                result = await audit.check_anchor(UUID(a["tenant_id"]), a["seq"], a["row_hash"])
                status = "ok" if result.ok else f"FAILED: {result.reason}"
                print(f"tenant {a['tenant_id']} seq {a['seq']}: {status}")  # noqa: T201
                failures += 0 if result.ok else 1
        finally:
            await close_resources(resources)
        return failures

    return 1 if asyncio.run(run()) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assetflow")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("db-prepare", help="create the app role and run migrations")
    sub.add_parser("worker", help="run the outbox relay, event consumers and SLA sweep")
    anchor = sub.add_parser("audit-anchor", help="print each tenant's newest audit chain link")
    anchor.add_argument("--out", type=Path, help="also append the lines to this file")
    check = sub.add_parser("audit-check", help="check saved anchors against the live audit chain")
    check.add_argument("file", type=Path)
    tenant = sub.add_parser("tenant-create", help="create a tenant with its first admin")
    tenant.add_argument("--slug", required=True)
    tenant.add_argument("--name", required=True)
    tenant.add_argument("--admin-email", required=True)
    args = parser.parse_args(argv)
    settings = load_settings()
    if args.command == "db-prepare":
        _db_prepare(settings)
    elif args.command == "worker":
        from assetflow.worker import run  # noqa: PLC0415 - keep CLI start-up light

        asyncio.run(run(settings))
    elif args.command == "audit-anchor":
        return _audit_anchor(settings, args.out)
    elif args.command == "audit-check":
        return _audit_check(settings, args.file)
    else:
        _tenant_create(settings, args.slug, args.name, args.admin_email)
    return 0


if __name__ == "__main__":
    sys.exit(main())
