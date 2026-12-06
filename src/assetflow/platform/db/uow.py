"""Unit of Work: one transaction, with the tenant bound for row-level security."""

from collections.abc import Callable
from types import TracebackType
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


class UnitOfWork:
    """Commit on clean exit, roll back on exception. `tenant_id=None` means no tenant context."""

    def __init__(self, engine: AsyncEngine, tenant_id: UUID | None) -> None:
        self._engine = engine
        self._tenant_id = tenant_id
        self._session: AsyncSession | None = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("UnitOfWork used outside 'async with'")
        return self._session

    async def __aenter__(self) -> "UnitOfWork":
        self._session = AsyncSession(self._engine, expire_on_commit=False)
        await self._session.begin()
        if self._tenant_id is not None:
            # is_local=true: scoped to this transaction, so pooled connections never leak a tenant.
            await self._session.execute(
                text("SELECT set_config('app.tenant_id', :tenant_id, true)"),
                {"tenant_id": str(self._tenant_id)},
            )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session = self.session
        try:
            if exc_type is None:
                await session.commit()
            else:
                await session.rollback()
        finally:
            await session.close()
            self._session = None


type UowFactory = Callable[[UUID | None], UnitOfWork]


def make_uow_factory(engine: AsyncEngine) -> UowFactory:
    def factory(tenant_id: UUID | None) -> UnitOfWork:
        return UnitOfWork(engine, tenant_id)

    return factory
