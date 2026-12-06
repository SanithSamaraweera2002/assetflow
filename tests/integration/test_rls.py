"""Row-level security: tenant isolation holds even when application code forgets the filter."""

from collections.abc import AsyncIterator, Callable
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from assetflow.modules.identity.repository import UserRepository
from assetflow.platform.config import Settings
from assetflow.platform.db.uow import UnitOfWork
from tests.integration.helpers import TenantFixture, make_tenant

pytestmark = pytest.mark.integration


@pytest.fixture
async def app_engine(app_url: str, migrated_db: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(app_url, pool_size=1, max_overflow=0)  # one connection: reuse
    yield engine
    await engine.dispose()


@pytest.fixture
async def two_tenants(
    integration_settings: Callable[..., Settings],
) -> tuple[TenantFixture, TenantFixture]:
    settings = integration_settings()
    return await make_tenant(settings, "rls-a"), await make_tenant(settings, "rls-b")


async def scalar(engine: AsyncEngine, sql: str, tenant: UUID | None, **params: object) -> object:
    async with engine.begin() as conn:
        if tenant is not None:
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)}
            )
        return (await conn.execute(text(sql), params)).scalar_one()


async def test_tenant_sees_only_its_own_rows_without_any_where_clause(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    a, b = two_tenants
    visible = await scalar(app_engine, "SELECT count(*) FROM users", a.tenant_id)
    own = await scalar(
        app_engine, "SELECT count(*) FROM users WHERE tenant_id = :t", a.tenant_id, t=a.tenant_id
    )
    assert visible == own == 1
    leaked = await scalar(
        app_engine, "SELECT count(*) FROM users WHERE id = :id", a.tenant_id, id=b.admin_id
    )
    assert leaked == 0


async def test_no_tenant_context_means_no_rows(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    assert await scalar(app_engine, "SELECT count(*) FROM users", None) == 0
    assert await scalar(app_engine, "SELECT count(*) FROM refresh_tokens", None) == 0
    assert await scalar(app_engine, "SELECT count(*) FROM tenants", None) == 0


async def test_tenant_does_not_leak_to_the_next_transaction_on_a_pooled_connection(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    a, _ = two_tenants
    assert await scalar(app_engine, "SELECT count(*) FROM users", a.tenant_id) == 1
    # Same physical connection (pool_size=1), no tenant set: GUC reverts to '' and must fail closed.
    assert await scalar(app_engine, "SELECT count(*) FROM users", None) == 0


async def test_cannot_insert_a_row_for_another_tenant(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    a, b = two_tenants

    async def insert_foreign_row() -> None:
        async with app_engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(a.tenant_id)}
            )
            await conn.execute(
                text(
                    "INSERT INTO users (tenant_id, email, password_hash, display_name, role) "
                    "VALUES (:t, 'x@example.com', 'h', 'X', 'requester')"
                ),
                {"t": str(b.tenant_id)},
            )

    with pytest.raises(DBAPIError, match="row-level security"):
        await insert_foreign_row()


async def test_cannot_update_another_tenants_rows(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    a, b = two_tenants
    async with app_engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(a.tenant_id)}
        )
        result = await conn.execute(
            text("UPDATE users SET display_name = 'pwned' WHERE id = :id"), {"id": str(b.admin_id)}
        )
    assert result.rowcount == 0


async def test_app_role_has_no_delete_on_users(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    a, _ = two_tenants
    with pytest.raises(ProgrammingError, match="permission denied"):
        await scalar(app_engine, "WITH d AS (DELETE FROM users RETURNING 1) SELECT 1", a.tenant_id)


async def test_repository_without_tenant_filter_still_returns_only_own_tenant(
    integration_settings: Callable[..., Settings],
    app_engine: AsyncEngine,
    two_tenants: tuple[TenantFixture, TenantFixture],
) -> None:
    a, b = two_tenants
    async with UnitOfWork(app_engine, a.tenant_id) as uow:
        # list_page has no tenant predicate by design; RLS is the only thing scoping it.
        rows = await UserRepository(uow.session).list_page(
            descending=False, after=None, limit=100, role=None, is_active=None
        )
    ids = {row.id for row in rows}
    assert a.admin_id in ids
    assert b.admin_id not in ids
    assert {row.tenant_id for row in rows} == {a.tenant_id}


# The outbox is read across tenants by SECURITY DEFINER functions that run as the table owner
# (the relay has no tenant to bind). RLS still applies to the app role, which is what matters.
NOT_FORCED = {"outbox_events"}


async def test_every_tenant_scoped_table_has_forced_rls(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' AND EXISTS ("
                    "  SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid "
                    "  AND a.attname = 'tenant_id' AND NOT a.attisdropped)"
                )
            )
        ).all()
    assert {r.relname for r in rows} >= {"users", "refresh_tokens"}
    for row in rows:
        assert row.relrowsecurity, f"{row.relname}: RLS not enabled"
        if row.relname in NOT_FORCED:
            continue
        assert row.relforcerowsecurity, f"{row.relname}: RLS not forced"


async def test_app_role_cannot_bypass_rls(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            )
        ).one()
    assert not any(row)


async def test_resolve_tenant_function_returns_only_the_id(
    app_engine: AsyncEngine, two_tenants: tuple[TenantFixture, TenantFixture]
) -> None:
    a, _ = two_tenants
    assert await scalar(app_engine, "SELECT af_resolve_tenant(:s)", None, s=a.slug) == a.tenant_id
    assert await scalar(app_engine, "SELECT af_resolve_tenant(:s)", None, s=str(uuid4())) is None
