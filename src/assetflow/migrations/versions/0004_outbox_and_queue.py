"""transactional outbox, processed-events ledger and the Procrastinate job queue schema

Revision ID: 0004
Revises: 0003
"""

from alembic import op
from procrastinate.schema import SchemaManager
from sqlalchemy.util import await_only

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def _run_script(sql: str) -> None:
    """Run a multi-statement script (Procrastinate's schema) over the raw asyncpg connection."""
    driver_connection = op.get_bind().connection.driver_connection
    await_only(driver_connection.execute(sql))  # type: ignore[union-attr]


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE outbox_events (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            aggregate_type text NOT NULL,
            aggregate_id uuid NOT NULL,
            type text NOT NULL,
            payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_outbox_events_unpublished ON outbox_events (created_at, id) "
        "WHERE published_at IS NULL"
    )
    # Enabled but not forced: the relay reads across tenants through the definer functions below.
    op.execute("ALTER TABLE outbox_events ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON outbox_events "
        f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
    )
    op.execute(
        """
        CREATE FUNCTION af_outbox_claim(p_limit integer)
        RETURNS TABLE (id uuid, tenant_id uuid, aggregate_id uuid, type text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT e.id, e.tenant_id, e.aggregate_id, e.type FROM public.outbox_events e
             WHERE e.published_at IS NULL ORDER BY e.created_at, e.id LIMIT least(p_limit, 500)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION af_outbox_mark_published(p_ids uuid[]) RETURNS integer
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            WITH done AS (
                UPDATE public.outbox_events SET published_at = now()
                 WHERE id = ANY (p_ids) AND published_at IS NULL RETURNING 1)
            SELECT count(*)::integer FROM done
        $$
        """
    )
    for fn in ("af_outbox_claim(integer)", "af_outbox_mark_published(uuid[])"):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO {APP_ROLE}")

    op.execute(
        """
        CREATE TABLE processed_events (
            consumer text NOT NULL,
            event_id uuid NOT NULL,
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            processed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (consumer, event_id)
        )
        """
    )
    op.execute("ALTER TABLE processed_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE processed_events FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON processed_events "
        f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON outbox_events TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON processed_events TO {APP_ROLE}")

    _run_script(SchemaManager.get_schema())
    op.execute(
        """
        DO $$
        DECLARE r record;
        BEGIN
            FOR r IN SELECT tablename FROM pg_tables
                      WHERE schemaname = 'public' AND tablename LIKE 'procrastinate\\_%' LOOP
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO __APP_ROLE__', r.tablename);
            END LOOP;
            FOR r IN SELECT sequencename FROM pg_sequences
                      WHERE schemaname = 'public' AND sequencename LIKE 'procrastinate\\_%' LOOP
                EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE %I TO __APP_ROLE__', r.sequencename);
            END LOOP;
        END $$
        """.replace("__APP_ROLE__", APP_ROLE)  # nosec B608 - role name is a module constant
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE r record;
        BEGIN
            FOR r IN SELECT tablename FROM pg_tables
                      WHERE schemaname = 'public' AND tablename LIKE 'procrastinate\\_%' LOOP
                EXECUTE format('DROP TABLE %I CASCADE', r.tablename);
            END LOOP;
            FOR r IN SELECT p.oid::regprocedure AS sig FROM pg_proc p
                       JOIN pg_namespace n ON n.oid = p.pronamespace
                      WHERE n.nspname = 'public' AND p.proname LIKE 'procrastinate\\_%' LOOP
                EXECUTE format('DROP FUNCTION %s CASCADE', r.sig);
            END LOOP;
        END $$
        """
    )
    for type_name in (
        "procrastinate_job_to_defer_v2",
        "procrastinate_job_status",
        "procrastinate_job_event_type",
        "procrastinate_lock_mode",
    ):
        op.execute(f"DROP TYPE IF EXISTS {type_name} CASCADE")
    op.execute("DROP FUNCTION af_outbox_mark_published(uuid[])")
    op.execute("DROP FUNCTION af_outbox_claim(integer)")
    op.execute("DROP TABLE processed_events")
    op.execute("DROP TABLE outbox_events")
