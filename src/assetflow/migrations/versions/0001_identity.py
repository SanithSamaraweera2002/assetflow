"""identity: tenants, users, refresh tokens, row-level security

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute("CREATE TYPE user_role AS ENUM ('admin', 'technician', 'requester', 'auditor')")

    op.execute(
        """
        CREATE TABLE tenants (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE users (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            email citext NOT NULL CHECK (length(email) BETWEEN 3 AND 254),
            password_hash text NOT NULL,
            display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 200),
            role user_role NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            token_version integer NOT NULL DEFAULT 1,
            version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, email),
            UNIQUE (tenant_id, id)
        )
        """
    )
    # Serves the keyset user list: WHERE tenant_id = ? ORDER BY created_at, id.
    op.execute("CREATE INDEX ix_users_tenant_id_created_at_id ON users (tenant_id, created_at, id)")
    op.execute(
        """
        CREATE TABLE refresh_tokens (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            user_id uuid NOT NULL,
            family_id uuid NOT NULL,
            parent_id uuid REFERENCES refresh_tokens (id),
            token_hash bytea NOT NULL UNIQUE,
            issued_at timestamptz NOT NULL,
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            revoked_at timestamptz,
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX ix_refresh_tokens_family_id ON refresh_tokens (family_id)")
    op.execute("CREATE INDEX ix_refresh_tokens_expires_at ON refresh_tokens (expires_at)")

    # tenants is the directory table: RLS enabled (not forced) so the definer function below works.
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_isolation ON tenants USING (id = {_TENANT})")
    for table in ("users", "refresh_tokens"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
        )

    # Login must find the tenant before a tenant context exists; expose only slug -> id.
    op.execute(
        """
        CREATE FUNCTION af_resolve_tenant(p_slug text) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$ SELECT id FROM public.tenants WHERE slug = p_slug $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION af_resolve_tenant(text) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION af_resolve_tenant(text) TO {APP_ROLE}")

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON tenants TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON users TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON refresh_tokens TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON alembic_version TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION af_resolve_tenant(text)")
    op.execute("DROP TABLE refresh_tokens")
    op.execute("DROP TABLE users")
    op.execute("DROP TABLE tenants")
    op.execute("DROP TYPE user_role")
