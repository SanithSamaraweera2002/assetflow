"""Idempotent creation of the restricted application role (run as an admin/owner role)."""

import asyncpg
from sqlalchemy.engine import make_url

_ROLE_ATTRIBUTES = "LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION"


async def bootstrap_app_role(admin_url: str, app_url: str) -> None:
    admin = make_url(admin_url)
    app = make_url(app_url)
    if not app.username or not app.password:
        raise ValueError("application database URL must include a username and password")
    connection = await asyncpg.connect(
        host=admin.host,
        port=admin.port,
        user=admin.username,
        password=admin.password,
        database=admin.database,
    )
    try:
        exists = await connection.fetchval(
            "SELECT 1 FROM pg_roles WHERE rolname = $1", app.username
        )
        verb = "ALTER ROLE" if exists else "CREATE ROLE"
        # format() with %I/%L quotes identifiers and literals server-side.
        statement = await connection.fetchval(
            f"SELECT format('{verb} %I WITH {_ROLE_ATTRIBUTES} PASSWORD %L', $1::text, $2::text)",
            app.username,
            app.password,
        )
        await connection.execute(statement)
        grant = await connection.fetchval(
            "SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), $1::text)",
            app.username,
        )
        await connection.execute(grant)
    finally:
        await connection.close()
