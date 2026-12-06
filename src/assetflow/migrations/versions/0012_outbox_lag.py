"""queue lag for metrics

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"


def upgrade() -> None:
    # Counts and ages only, across tenants; no tenant data leaves the function.
    op.execute(
        """
        CREATE FUNCTION af_outbox_lag(OUT pending bigint, OUT oldest_age_s double precision)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT count(*), coalesce(extract(epoch FROM now() - min(created_at)), 0)::float8
              FROM public.outbox_events WHERE published_at IS NULL
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION af_outbox_lag() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION af_outbox_lag() TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION af_outbox_lag()")
