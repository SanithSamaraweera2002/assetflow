"""Real PostgreSQL 18 and Redis 8 via Testcontainers (no SQLite stand-ins)."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy.engine import make_url
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from assetflow.main import create_app
from assetflow.platform.config import Settings
from assetflow.platform.db import migrate
from assetflow.platform.db.bootstrap import bootstrap_app_role

pytestmark = pytest.mark.integration

APP_ROLE_PASSWORD = "app-role-test-password"


def run_blocking[T](fn: Callable[..., T], *args: Any) -> T:
    """Run sync code that starts its own event loop (Alembic) away from the test loop."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(fn, *args).result()


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:18-alpine", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
def owner_url(postgres_container: PostgresContainer) -> str:
    return postgres_container.get_connection_url()  # the container's superuser


@pytest.fixture(scope="session")
def app_url(owner_url: str) -> str:
    url = make_url(owner_url).set(username="assetflow_app", password=APP_ROLE_PASSWORD)
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated_db(owner_url: str, app_url: str) -> None:
    run_blocking(asyncio.run, bootstrap_app_role(owner_url, app_url))
    run_blocking(migrate.upgrade, owner_url)


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    with RedisContainer("redis:8-alpine") as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"


@pytest.fixture
def integration_settings(
    make_settings: Callable[..., Settings],
    owner_url: str,
    app_url: str,
    redis_url: str,
    migrated_db: None,
) -> Callable[..., Settings]:
    def factory(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "database_url": app_url,
            "migration_database_url": owner_url,
            "redis_url": redis_url,
        }
        values.update(overrides)
        return make_settings(**values)

    return factory


@pytest.fixture
def client_factory() -> Callable[..., AsyncIterator[httpx.AsyncClient]]:
    async def factory(
        settings: Settings, client_ip: str = "127.0.0.1"
    ) -> AsyncIterator[httpx.AsyncClient]:
        app = create_app(settings)
        async with LifespanManager(app):
            transport = httpx.ASGITransport(app=app, client=(client_ip, 4321))
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                yield client

    return factory


@pytest.fixture
async def client(
    integration_settings: Callable[..., Settings],
    client_factory: Callable[..., AsyncIterator[httpx.AsyncClient]],
) -> AsyncIterator[httpx.AsyncClient]:
    async for c in client_factory(integration_settings()):
        yield c
