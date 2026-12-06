"""Operator commands: database bootstrap/migrate and tenant provisioning (owner role only)."""

import argparse
import asyncio
import getpass
import os
import sys

from sqlalchemy.ext.asyncio import create_async_engine

from assetflow.modules.identity.api import PasswordService, provision_tenant
from assetflow.platform.config import Settings, load_settings
from assetflow.platform.db import migrate
from assetflow.platform.db.bootstrap import bootstrap_app_role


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assetflow")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("db-prepare", help="create the app role and run migrations")
    sub.add_parser("worker", help="run the outbox relay, event consumers and SLA sweep")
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
    else:
        _tenant_create(settings, args.slug, args.name, args.admin_email)
    return 0


if __name__ == "__main__":
    sys.exit(main())
