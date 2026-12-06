"""tickets, comments, attachment metadata, SLA calendars/policies/clocks, notifications

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"

# Mirrors assetflow.modules.tickets.domain.TRANSITIONS; a test asserts they are identical.
TRANSITIONS = [
    ("new", "triaged"),
    ("new", "closed"),
    ("triaged", "in_progress"),
    ("triaged", "closed"),
    ("in_progress", "waiting"),
    ("in_progress", "resolved"),
    ("waiting", "in_progress"),
    ("resolved", "in_progress"),
    ("resolved", "closed"),
]

TENANT_TABLES = (
    "ticket_counters",
    "tickets",
    "ticket_events",
    "comments",
    "attachments_meta",
    "notifications",
    "business_calendars",
    "holidays",
    "sla_policies",
    "sla_clocks",
)


def upgrade() -> None:
    op.execute(
        "CREATE TYPE ticket_state AS ENUM "
        "('new', 'triaged', 'in_progress', 'waiting', 'resolved', 'closed')"
    )
    op.execute("CREATE TYPE ticket_priority AS ENUM ('critical', 'high', 'medium', 'low')")
    op.execute(
        "CREATE TYPE ticket_category AS ENUM ('hardware', 'software', 'access', 'network', 'other')"
    )
    op.execute("CREATE TYPE comment_visibility AS ENUM ('public', 'internal')")
    op.execute("CREATE TYPE sla_target AS ENUM ('response', 'resolution')")
    op.execute("CREATE TYPE sla_clock_state AS ENUM ('pending', 'running', 'paused', 'stopped')")

    op.execute(
        "CREATE TABLE ticket_allowed_transitions ("
        "from_state ticket_state NOT NULL, to_state ticket_state NOT NULL, "
        "PRIMARY KEY (from_state, to_state))"
    )
    values = ", ".join(f"('{a}', '{b}')" for a, b in TRANSITIONS)
    op.execute(f"INSERT INTO ticket_allowed_transitions VALUES {values}")  # noqa: S608  # nosec B608

    op.execute(
        """
        CREATE TABLE ticket_counters (
            tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
            last_number integer NOT NULL DEFAULT 0
        )
        """
    )
    op.execute(
        """
        CREATE TABLE tickets (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            number integer NOT NULL,
            requester_id uuid NOT NULL,
            assignee_id uuid,
            asset_id uuid,
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
            description text NOT NULL CHECK (length(description) <= 10000),
            category ticket_category NOT NULL DEFAULT 'other',
            priority ticket_priority NOT NULL DEFAULT 'medium',
            state ticket_state NOT NULL DEFAULT 'new',
            resolved_at timestamptz,
            closed_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, id),
            UNIQUE (tenant_id, number),
            FOREIGN KEY (tenant_id, requester_id) REFERENCES users (tenant_id, id),
            FOREIGN KEY (tenant_id, assignee_id) REFERENCES users (tenant_id, id),
            FOREIGN KEY (tenant_id, asset_id) REFERENCES assets (tenant_id, id),
            CONSTRAINT ck_tickets_assignee CHECK (
                state NOT IN ('in_progress', 'waiting', 'resolved') OR assignee_id IS NOT NULL),
            CONSTRAINT ck_tickets_resolved CHECK (state <> 'resolved' OR resolved_at IS NOT NULL),
            CONSTRAINT ck_tickets_closed CHECK ((state = 'closed') = (closed_at IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_tickets_created ON tickets (tenant_id, created_at, id)")
    op.execute("CREATE INDEX ix_tickets_state ON tickets (tenant_id, state, created_at, id)")
    op.execute(
        "CREATE INDEX ix_tickets_requester ON tickets (tenant_id, requester_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_tickets_assignee ON tickets (tenant_id, assignee_id, created_at, id) "
        "WHERE assignee_id IS NOT NULL"
    )

    op.execute(
        """
        CREATE TABLE ticket_events (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            from_state ticket_state,
            to_state ticket_state NOT NULL,
            actor_id uuid NOT NULL,
            reason text CHECK (length(reason) <= 500),
            occurred_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, ticket_id) REFERENCES tickets (tenant_id, id),
            FOREIGN KEY (tenant_id, actor_id) REFERENCES users (tenant_id, id),
            FOREIGN KEY (from_state, to_state)
                REFERENCES ticket_allowed_transitions (from_state, to_state)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_ticket_events_ticket ON ticket_events "
        "(tenant_id, ticket_id, occurred_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE comments (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            author_id uuid NOT NULL,
            body text NOT NULL CHECK (length(body) BETWEEN 1 AND 10000),
            visibility comment_visibility NOT NULL DEFAULT 'public',
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, ticket_id) REFERENCES tickets (tenant_id, id),
            FOREIGN KEY (tenant_id, author_id) REFERENCES users (tenant_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_comments_ticket ON comments (tenant_id, ticket_id, created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE attachments_meta (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            uploaded_by uuid NOT NULL,
            filename text NOT NULL CHECK (length(filename) BETWEEN 1 AND 255),
            content_type text NOT NULL CHECK (content_type IN (
                'image/png', 'image/jpeg', 'application/pdf', 'text/plain', 'text/csv')),
            size_bytes bigint NOT NULL CHECK (size_bytes BETWEEN 1 AND 10485760),
            sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            storage_key text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, ticket_id) REFERENCES tickets (tenant_id, id),
            FOREIGN KEY (tenant_id, uploaded_by) REFERENCES users (tenant_id, id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_attachments_ticket ON attachments_meta "
        "(tenant_id, ticket_id, created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE notifications (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            user_id uuid NOT NULL,
            event_id uuid NOT NULL,
            kind text NOT NULL,
            ticket_id uuid,
            message text NOT NULL CHECK (length(message) <= 500),
            created_at timestamptz NOT NULL DEFAULT now(),
            read_at timestamptz,
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id),
            UNIQUE (user_id, event_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_notifications_user ON notifications "
        "(tenant_id, user_id, created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE business_calendars (
            tenant_id uuid PRIMARY KEY REFERENCES tenants (id),
            tz text NOT NULL,
            weekly_hours jsonb NOT NULL,
            version integer NOT NULL DEFAULT 1,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE holidays (
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            day date NOT NULL,
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            PRIMARY KEY (tenant_id, day)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE sla_policies (
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            priority ticket_priority NOT NULL,
            response_minutes integer NOT NULL CHECK (response_minutes > 0),
            resolution_minutes integer NOT NULL CHECK (resolution_minutes > 0),
            PRIMARY KEY (tenant_id, priority)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE sla_clocks (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            ticket_id uuid NOT NULL,
            target sla_target NOT NULL,
            state sla_clock_state NOT NULL,
            target_seconds integer NOT NULL CHECK (target_seconds > 0),
            remaining_seconds integer NOT NULL CHECK (remaining_seconds >= 0),
            due_at timestamptz,
            last_resumed_at timestamptz,
            breached_at timestamptz,
            FOREIGN KEY (tenant_id, ticket_id) REFERENCES tickets (tenant_id, id),
            UNIQUE (ticket_id, target),
            CONSTRAINT ck_sla_clocks_due CHECK ((state = 'running') = (due_at IS NOT NULL))
        )
        """
    )
    # The breach sweep only ever looks at running, not-yet-breached clocks.
    op.execute(
        "CREATE INDEX ix_sla_clocks_sweep ON sla_clocks (due_at) "
        "WHERE state = 'running' AND breached_at IS NULL"
    )
    op.execute(
        """
        CREATE FUNCTION af_sla_due_clocks(p_limit integer)
        RETURNS TABLE (id uuid, tenant_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT c.id, c.tenant_id FROM public.sla_clocks c
             WHERE c.state = 'running' AND c.breached_at IS NULL AND c.due_at < now()
             ORDER BY c.due_at LIMIT least(p_limit, 500)
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION af_sla_due_clocks(integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION af_sla_due_clocks(integer) TO {APP_ROLE}")

    op.execute(
        """
        CREATE FUNCTION af_ticket_guard_state() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.state <> 'new' THEN
                    RAISE EXCEPTION 'new tickets must start as new' USING ERRCODE = 'check_violation';
                END IF;
            ELSIF NEW.state IS DISTINCT FROM OLD.state AND NOT EXISTS (
                SELECT 1 FROM ticket_allowed_transitions
                 WHERE from_state = OLD.state AND to_state = NEW.state) THEN
                RAISE EXCEPTION 'illegal ticket transition % -> %', OLD.state, NEW.state
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER tickets_guard_state BEFORE INSERT OR UPDATE OF state ON tickets "
        "FOR EACH ROW EXECUTE FUNCTION af_ticket_guard_state()"
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
        )
    op.execute(f"GRANT SELECT ON ticket_allowed_transitions TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON ticket_counters, tickets TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON ticket_events, comments, attachments_meta TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON notifications TO {APP_ROLE}")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ON business_calendars, sla_policies, sla_clocks TO {APP_ROLE}"
    )
    op.execute(f"GRANT SELECT, INSERT, DELETE ON holidays TO {APP_ROLE}")


def downgrade() -> None:
    for table in (
        "sla_clocks",
        "sla_policies",
        "holidays",
        "business_calendars",
        "notifications",
        "attachments_meta",
        "comments",
        "ticket_events",
        "tickets",
        "ticket_counters",
        "ticket_allowed_transitions",
    ):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION af_sla_due_clocks(integer)")
    op.execute("DROP FUNCTION af_ticket_guard_state()")
    for type_name in (
        "sla_clock_state",
        "sla_target",
        "comment_visibility",
        "ticket_category",
        "ticket_priority",
        "ticket_state",
    ):
        op.execute(f"DROP TYPE {type_name}")
