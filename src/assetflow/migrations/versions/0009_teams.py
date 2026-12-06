"""teams, team membership, and an owning team on tickets

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE teams (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            description text NOT NULL DEFAULT '' CHECK (length(description) <= 500),
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_teams_name ON teams (tenant_id, lower(name))")
    op.execute(
        """
        CREATE TABLE team_members (
            tenant_id uuid NOT NULL,
            team_id uuid NOT NULL,
            user_id uuid NOT NULL,
            added_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (team_id, user_id),
            FOREIGN KEY (tenant_id, team_id) REFERENCES teams (tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX ix_team_members_user ON team_members (tenant_id, user_id)")
    op.execute("ALTER TABLE tickets ADD COLUMN team_id uuid")
    op.execute(
        "ALTER TABLE tickets ADD FOREIGN KEY (tenant_id, team_id) REFERENCES teams (tenant_id, id) "
        "ON DELETE SET NULL (team_id)"
    )
    for table in ("teams", "team_members"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
        )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON teams, team_members TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("ALTER TABLE tickets DROP COLUMN team_id")
    op.execute("DROP TABLE team_members")
    op.execute("DROP TABLE teams")
