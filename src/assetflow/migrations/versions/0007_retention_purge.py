"""retention: one definer function that purges expired operational rows across tenants

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION af_purge_expired(
            p_refresh_grace interval, p_idempotency interval,
            p_processed interval, p_read_notifications interval)
        RETURNS TABLE (refresh_tokens integer, idempotency_keys integer,
                       processed_events integer, notifications integer)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
        DECLARE r integer; i integer; p integer; n integer;
        BEGIN
            -- A whole family at once: children reference their parents.
            DELETE FROM public.refresh_tokens t WHERE NOT EXISTS (
                SELECT 1 FROM public.refresh_tokens k
                 WHERE k.family_id = t.family_id AND k.expires_at >= now() - p_refresh_grace);
            GET DIAGNOSTICS r = ROW_COUNT;
            DELETE FROM public.idempotency_keys WHERE created_at < now() - p_idempotency;
            GET DIAGNOSTICS i = ROW_COUNT;
            DELETE FROM public.processed_events WHERE processed_at < now() - p_processed;
            GET DIAGNOSTICS p = ROW_COUNT;
            DELETE FROM public.notifications
             WHERE read_at IS NOT NULL AND read_at < now() - p_read_notifications;
            GET DIAGNOSTICS n = ROW_COUNT;
            RETURN QUERY SELECT r, i, p, n;
        END $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION af_purge_expired(interval, interval, interval, interval) FROM PUBLIC"
    )
    op.execute(
        f"GRANT EXECUTE ON FUNCTION af_purge_expired(interval, interval, interval, interval) "
        f"TO {APP_ROLE}"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION af_purge_expired(interval, interval, interval, interval)")
