"""triage suggestions (a proposal for a ticket's category, priority and assignee)

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE triage_suggestions (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            category ticket_category NOT NULL,
            priority ticket_priority NOT NULL,
            assignee_id uuid,
            confidence numeric(3, 2) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
            rationale text NOT NULL CHECK (length(rationale) <= 300),
            source text NOT NULL CHECK (source IN ('llm', 'rules', 'rules_fallback')),
            fallback_reason text CHECK (length(fallback_reason) <= 100),
            model text,
            latency_ms integer,
            tokens_in integer,
            tokens_out integer,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'accepted', 'rejected')),
            decided_by uuid,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, ticket_id) REFERENCES tickets (tenant_id, id),
            FOREIGN KEY (tenant_id, assignee_id) REFERENCES users (tenant_id, id),
            UNIQUE (ticket_id),
            CHECK ((status = 'pending') = (decided_at IS NULL))
        )
        """
    )
    op.execute("ALTER TABLE triage_suggestions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE triage_suggestions FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON triage_suggestions "
        f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON triage_suggestions TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE triage_suggestions")
