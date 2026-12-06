"""Migrations (up/down/up, no drift from the ORM) and boot-time safety checks."""

import uuid
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow.main import create_app
from assetflow.platform.config import Settings
from assetflow.platform.db import migrate
from assetflow.platform.db.base import Base
from assetflow.platform.db.checks import UnsafeDatabaseRoleError
from tests.integration.conftest import run_blocking

pytestmark = pytest.mark.integration
APP_ROLE = "assetflow_app"


@pytest.fixture
async def owner_engine(owner_url: str, migrated_db: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(owner_url)
    yield engine
    await engine.dispose()


async def fresh_database(owner_engine: AsyncEngine, owner_url: str) -> str:
    name = f"mig_{uuid.uuid4().hex[:10]}"
    admin = owner_engine.execution_options(isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{name}"'))
        await conn.execute(text(f'GRANT CONNECT ON DATABASE "{name}" TO {APP_ROLE}'))
    return make_url(owner_url).set(database=name).render_as_string(hide_password=False)


async def tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return {r[0] for r in rows}
    finally:
        await engine.dispose()


async def test_upgrade_downgrade_upgrade_round_trip(
    owner_engine: AsyncEngine, owner_url: str
) -> None:
    url = await fresh_database(owner_engine, owner_url)
    run_blocking(migrate.upgrade, url)
    assert {"tenants", "users", "refresh_tokens", "alembic_version"} <= await tables(url)

    run_blocking(migrate.downgrade, url, "base")
    assert await tables(url) <= {"alembic_version"}

    run_blocking(migrate.upgrade, url)
    assert {"tenants", "users", "refresh_tokens"} <= await tables(url)


async def test_orm_metadata_has_no_drift_from_the_migrated_schema(
    owner_engine: AsyncEngine,
) -> None:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = 'public'"
            )
        )
        actual: dict[str, set[str]] = {}
        for table, column in rows:
            actual.setdefault(table, set()).add(column)
    for table in Base.metadata.sorted_tables:
        assert table.name in actual, f"{table.name} missing in DB"
        assert {c.name for c in table.columns} == actual[table.name], table.name


async def test_api_refuses_to_start_as_a_superuser(
    integration_settings: Callable[..., Settings], owner_url: str
) -> None:
    settings = integration_settings(database_url=owner_url)
    app = create_app(settings)
    with pytest.raises(UnsafeDatabaseRoleError, match="BYPASSRLS"):
        async with LifespanManager(app):
            pass


async def test_readiness_fails_when_the_schema_is_behind(
    owner_engine: AsyncEngine,
    owner_url: str,
    integration_settings: Callable[..., Settings],
) -> None:
    url = await fresh_database(owner_engine, owner_url)
    run_blocking(migrate.upgrade, url)
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE alembic_version SET version_num = '0000'"))
    await engine.dispose()

    app_url = make_url(url).set(username=APP_ROLE, password="app-role-test-password")
    settings = integration_settings(database_url=app_url.render_as_string(hide_password=False))
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["migrations"] == "unavailable"
