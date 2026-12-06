"""sla_clocks.ticket_priority: a trigger-maintained copy so the SLA report needs no join

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE sla_clocks ADD COLUMN ticket_priority ticket_priority")
    op.execute(
        "UPDATE sla_clocks c SET ticket_priority = t.priority "
        "FROM tickets t WHERE t.id = c.ticket_id"
    )
    op.execute("ALTER TABLE sla_clocks ALTER COLUMN ticket_priority SET NOT NULL")
    op.execute(
        """
        CREATE FUNCTION af_clock_copy_priority() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            SELECT priority INTO STRICT NEW.ticket_priority FROM tickets WHERE id = NEW.ticket_id;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER sla_clocks_copy_priority BEFORE INSERT ON sla_clocks "
        "FOR EACH ROW EXECUTE FUNCTION af_clock_copy_priority()"
    )
    op.execute(
        """
        CREATE FUNCTION af_ticket_push_priority() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE sla_clocks SET ticket_priority = NEW.priority WHERE ticket_id = NEW.id;
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER tickets_push_priority AFTER UPDATE OF priority ON tickets "
        "FOR EACH ROW WHEN (OLD.priority IS DISTINCT FROM NEW.priority) "
        "EXECUTE FUNCTION af_ticket_push_priority()"
    )
    op.execute(
        "CREATE INDEX ix_sla_clocks_report ON sla_clocks (tenant_id, ticket_priority, target) "
        "INCLUDE (breached_at) WHERE state <> 'pending'"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER tickets_push_priority ON tickets")
    op.execute("DROP FUNCTION af_ticket_push_priority()")
    op.execute("DROP TRIGGER sla_clocks_copy_priority ON sla_clocks")
    op.execute("DROP FUNCTION af_clock_copy_priority()")
    op.execute("DROP INDEX ix_sla_clocks_report")
    op.execute("ALTER TABLE sla_clocks DROP COLUMN ticket_priority")
