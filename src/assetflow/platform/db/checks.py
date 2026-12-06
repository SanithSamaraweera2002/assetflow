"""Boot-time safety checks on the runtime database role and schema version."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from assetflow.platform.db.migrate import head_revision


class UnsafeDatabaseRoleError(RuntimeError):
    """The API must not run as a role that can bypass row-level security."""


async def ensure_least_privilege_role(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT current_user AS name, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            )
        ).one()
    if row.rolsuper or row.rolbypassrls:
        raise UnsafeDatabaseRoleError(
            f"database role '{row.name}' is superuser or BYPASSRLS; "
            "run the API as the restricted application role"
        )


async def migrations_current(engine: AsyncEngine) -> bool:
    async with engine.connect() as connection:
        version = (
            await connection.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar_one_or_none()
    return version == head_revision()
