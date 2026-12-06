"""audit log: append-only, per-tenant hash chain computed by the database

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE audit_log (
            tenant_id uuid NOT NULL,
            seq bigint NOT NULL,
            id uuid NOT NULL DEFAULT uuidv7(),
            occurred_at timestamptz NOT NULL,
            actor_id uuid,
            action text NOT NULL CHECK (length(action) BETWEEN 1 AND 100),
            resource_type text NOT NULL CHECK (length(resource_type) BETWEEN 1 AND 50),
            resource_id text NOT NULL CHECK (length(resource_id) BETWEEN 1 AND 100),
            details jsonb NOT NULL DEFAULT '{}'::jsonb,
            prev_hash bytea NOT NULL,
            row_hash bytea NOT NULL,
            PRIMARY KEY (tenant_id, seq),
            UNIQUE (id),
            FOREIGN KEY (tenant_id, actor_id) REFERENCES users (tenant_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_audit_log_resource ON audit_log "
        "(tenant_id, resource_type, resource_id, seq DESC)"
    )
    # The caller supplies only the business fields; seq, time and both hashes are set here.
    # Appends for one tenant serialise on the advisory lock (held to commit).
    op.execute(
        """
        CREATE FUNCTION af_audit_before_insert() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            last_seq bigint;
            last_hash bytea;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended(NEW.tenant_id::text, 0));
            SELECT seq, row_hash INTO last_seq, last_hash
              FROM audit_log WHERE tenant_id = NEW.tenant_id ORDER BY seq DESC LIMIT 1;
            IF last_seq IS NULL THEN
                NEW.seq := 1;
                NEW.prev_hash := sha256(convert_to('assetflow-genesis|' || NEW.tenant_id::text, 'UTF8'));
            ELSE
                NEW.seq := last_seq + 1;
                NEW.prev_hash := last_hash;
            END IF;
            NEW.occurred_at := clock_timestamp();
            NEW.row_hash := sha256(NEW.prev_hash || convert_to(
                NEW.tenant_id::text || '|' || NEW.seq::text || '|'
                || (extract(epoch from NEW.occurred_at) * 1000000)::bigint::text || '|'
                || coalesce(NEW.actor_id::text, '') || '|' || NEW.action || '|'
                || NEW.resource_type || '|' || NEW.resource_id || '|' || NEW.details::text,
                'UTF8'));
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER audit_log_before_insert BEFORE INSERT ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION af_audit_before_insert()"
    )
    op.execute(
        """
        CREATE FUNCTION af_audit_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only' USING ERRCODE = 'insufficient_privilege';
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_update_delete BEFORE UPDATE OR DELETE ON audit_log "
        "FOR EACH ROW EXECUTE FUNCTION af_audit_immutable()"
    )
    op.execute(
        "CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION af_audit_immutable()"
    )

    op.execute("ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_log FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON audit_log "
        f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT ON audit_log TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE audit_log")
    op.execute("DROP FUNCTION af_audit_before_insert()")
    op.execute("DROP FUNCTION af_audit_immutable()")
