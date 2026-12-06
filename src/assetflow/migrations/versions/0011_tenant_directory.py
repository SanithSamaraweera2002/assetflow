"""tenant directory function for operator jobs (audit anchoring)

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"


def upgrade() -> None:
    # Lists tenant ids only (no names, no data), so a background job can visit each tenant under
    # that tenant's own row-level security context instead of reading across tenants.
    op.execute(
        """
        CREATE FUNCTION af_tenant_ids() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$ SELECT id FROM public.tenants ORDER BY id $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION af_tenant_ids() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION af_tenant_ids() TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP FUNCTION af_tenant_ids()")
