"""assets, state history, assignments, idempotency keys

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"

# Mirrors assetflow.modules.assets.domain.TRANSITIONS; a test asserts they are identical.
TRANSITIONS = [
    ("procured", "in_stock"),
    ("procured", "retired"),
    ("in_stock", "assigned"),
    ("in_stock", "in_repair"),
    ("in_stock", "retired"),
    ("assigned", "in_stock"),
    ("assigned", "in_repair"),
    ("in_repair", "in_stock"),
    ("in_repair", "retired"),
    ("retired", "disposed"),
]


def upgrade() -> None:
    op.execute("CREATE TYPE asset_type AS ENUM ('laptop', 'license', 'peripheral')")
    op.execute(
        "CREATE TYPE asset_state AS ENUM "
        "('procured', 'in_stock', 'assigned', 'in_repair', 'retired', 'disposed')"
    )
    op.execute(
        """
        CREATE TABLE asset_allowed_transitions (
            from_state asset_state NOT NULL,
            to_state asset_state NOT NULL,
            PRIMARY KEY (from_state, to_state)
        )
        """
    )
    values = ", ".join(f"('{a}', '{b}')" for a, b in TRANSITIONS)
    op.execute(f"INSERT INTO asset_allowed_transitions (from_state, to_state) VALUES {values}")  # noqa: S608  # nosec B608 - constants

    op.execute(
        """
        CREATE TABLE assets (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            type asset_type NOT NULL,
            tag text NOT NULL CHECK (length(tag) BETWEEN 1 AND 64),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            serial text CHECK (length(serial) BETWEEN 1 AND 200),
            state asset_state NOT NULL DEFAULT 'procured',
            purchase_date date NOT NULL,
            purchase_cost numeric(12, 2) NOT NULL CHECK (purchase_cost >= 0),
            salvage_value numeric(12, 2) NOT NULL DEFAULT 0,
            useful_life_months integer NOT NULL CHECK (useful_life_months > 0),
            warranty_end date,
            license_seats integer,
            disposed_at timestamptz,
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, id),
            CONSTRAINT ck_assets_salvage CHECK (salvage_value BETWEEN 0 AND purchase_cost),
            CONSTRAINT ck_assets_disposed CHECK ((state = 'disposed') = (disposed_at IS NOT NULL)),
            CONSTRAINT ck_assets_seats CHECK (
                (type = 'license') = (license_seats IS NOT NULL)
                AND (license_seats IS NULL OR license_seats > 0))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_assets_tenant_id_lower_tag ON assets (tenant_id, lower(tag))"
    )
    op.execute(
        "CREATE INDEX ix_assets_tenant_id_created_at_id ON assets (tenant_id, created_at, id)"
    )
    op.execute(
        "CREATE INDEX ix_assets_tenant_id_state_created_at_id "
        "ON assets (tenant_id, state, created_at, id)"
    )

    op.execute(
        """
        CREATE TABLE asset_state_history (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            from_state asset_state,
            to_state asset_state NOT NULL,
            actor_id uuid NOT NULL,
            reason text CHECK (length(reason) <= 500),
            occurred_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, asset_id) REFERENCES assets (tenant_id, id),
            FOREIGN KEY (tenant_id, actor_id) REFERENCES users (tenant_id, id),
            FOREIGN KEY (from_state, to_state)
                REFERENCES asset_allowed_transitions (from_state, to_state)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_asset_state_history_asset ON asset_state_history "
        "(tenant_id, asset_id, occurred_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE assignments (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            user_id uuid NOT NULL,
            assigned_by uuid NOT NULL,
            assigned_at timestamptz NOT NULL,
            returned_at timestamptz,
            FOREIGN KEY (tenant_id, asset_id) REFERENCES assets (tenant_id, id),
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id),
            FOREIGN KEY (tenant_id, assigned_by) REFERENCES users (tenant_id, id),
            CONSTRAINT ck_assignments_returned CHECK (returned_at IS NULL OR returned_at >= assigned_at)
        )
        """
    )
    # At most one open assignment per asset, enforced by the database.
    op.execute(
        "CREATE UNIQUE INDEX ux_assignments_open ON assignments (asset_id) WHERE returned_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_assignments_user ON assignments (tenant_id, user_id, assigned_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_assignments_asset ON assignments (tenant_id, asset_id, assigned_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE TABLE idempotency_keys (
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            actor_id uuid NOT NULL,
            key uuid NOT NULL,
            request_hash bytea NOT NULL,
            response_code integer NOT NULL,
            response_body jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, actor_id, key)
        )
        """
    )
    op.execute("CREATE INDEX ix_idempotency_keys_created_at ON idempotency_keys (created_at)")

    # Database level of the state machine: illegal pairs cannot be written, whoever writes.
    op.execute(
        """
        CREATE FUNCTION af_asset_guard_state() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.state <> 'procured' THEN
                    RAISE EXCEPTION 'new assets must start as procured' USING ERRCODE = 'check_violation';
                END IF;
            ELSIF NEW.state IS DISTINCT FROM OLD.state AND NOT EXISTS (
                SELECT 1 FROM asset_allowed_transitions
                 WHERE from_state = OLD.state AND to_state = NEW.state) THEN
                RAISE EXCEPTION 'illegal asset transition % -> %', OLD.state, NEW.state
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER assets_guard_state BEFORE INSERT OR UPDATE OF state ON assets "
        "FOR EACH ROW EXECUTE FUNCTION af_asset_guard_state()"
    )
    # state = 'assigned' exactly when an open assignment exists; checked at commit.
    op.execute(
        """
        CREATE FUNCTION af_check_assignment_invariant() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            target uuid;
            current_state asset_state;
            has_open boolean;
        BEGIN
            IF TG_TABLE_NAME = 'assets' THEN target := NEW.id; ELSE target := NEW.asset_id; END IF;
            SELECT state INTO current_state FROM assets WHERE id = target;
            IF NOT FOUND THEN RETURN NULL; END IF;
            SELECT EXISTS (SELECT 1 FROM assignments WHERE asset_id = target AND returned_at IS NULL)
              INTO has_open;
            IF (current_state = 'assigned') <> has_open THEN
                RAISE EXCEPTION 'asset % state % disagrees with its open assignments', target, current_state
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER assets_assignment_invariant AFTER INSERT OR UPDATE OF state ON assets "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION af_check_assignment_invariant()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER assignments_assignment_invariant "
        "AFTER INSERT OR UPDATE ON assignments "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION af_check_assignment_invariant()"
    )

    for table in ("assets", "asset_state_history", "assignments", "idempotency_keys"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
        )
    op.execute(f"GRANT SELECT ON asset_allowed_transitions TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON assets TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON asset_state_history TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON assignments TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON idempotency_keys TO {APP_ROLE}")


def downgrade() -> None:
    for table in (
        "idempotency_keys",
        "assignments",
        "asset_state_history",
        "assets",
        "asset_allowed_transitions",
    ):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION af_check_assignment_invariant()")
    op.execute("DROP FUNCTION af_asset_guard_state()")
    op.execute("DROP TYPE asset_state")
    op.execute("DROP TYPE asset_type")
