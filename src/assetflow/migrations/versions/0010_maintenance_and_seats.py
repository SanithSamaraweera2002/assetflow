"""maintenance records and licence seat assignments

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

APP_ROLE = "assetflow_app"
_TENANT = "nullif(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.execute("CREATE TYPE maintenance_kind AS ENUM ('repair', 'maintenance', 'inspection')")
    op.execute(
        """
        CREATE TABLE maintenance_records (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            kind maintenance_kind NOT NULL,
            description text NOT NULL CHECK (length(description) BETWEEN 1 AND 2000),
            outcome text CHECK (length(outcome) <= 2000),
            cost numeric(12, 2) CHECK (cost >= 0),
            opened_by uuid NOT NULL,
            opened_at timestamptz NOT NULL DEFAULT now(),
            closed_by uuid,
            closed_at timestamptz,
            FOREIGN KEY (tenant_id, asset_id) REFERENCES assets (tenant_id, id),
            FOREIGN KEY (tenant_id, opened_by) REFERENCES users (tenant_id, id),
            FOREIGN KEY (tenant_id, closed_by) REFERENCES users (tenant_id, id),
            CHECK ((closed_at IS NULL) = (closed_by IS NULL)),
            CHECK (closed_at IS NULL OR closed_at >= opened_at)
        )
        """
    )
    # At most one open record per asset, enforced by the database.
    op.execute(
        "CREATE UNIQUE INDEX ux_maintenance_open ON maintenance_records (asset_id) "
        "WHERE closed_at IS NULL"
    )
    op.execute(
        "CREATE INDEX ix_maintenance_asset ON maintenance_records "
        "(tenant_id, asset_id, opened_at DESC, id DESC)"
    )
    op.execute(
        """
        CREATE TABLE license_seats (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            user_id uuid NOT NULL,
            assigned_by uuid NOT NULL,
            assigned_at timestamptz NOT NULL DEFAULT now(),
            released_at timestamptz,
            FOREIGN KEY (tenant_id, asset_id) REFERENCES assets (tenant_id, id),
            FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id),
            FOREIGN KEY (tenant_id, assigned_by) REFERENCES users (tenant_id, id),
            CHECK (released_at IS NULL OR released_at >= assigned_at)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_license_seat_open ON license_seats (asset_id, user_id) "
        "WHERE released_at IS NULL"
    )
    op.execute("CREATE INDEX ix_license_seats_asset ON license_seats (tenant_id, asset_id)")
    # A licence never has more open seats than it owns, whoever writes. The asset row lock
    # serialises concurrent assignments of the same licence.
    op.execute(
        """
        CREATE FUNCTION af_license_seat_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE total integer; used integer;
        BEGIN
            SELECT license_seats INTO total FROM assets WHERE id = NEW.asset_id FOR UPDATE;
            IF total IS NULL THEN
                RAISE EXCEPTION 'asset is not a licence' USING ERRCODE = 'check_violation';
            END IF;
            SELECT count(*) INTO used FROM license_seats
             WHERE asset_id = NEW.asset_id AND released_at IS NULL;
            IF used >= total THEN
                RAISE EXCEPTION 'no free seats' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER license_seats_guard BEFORE INSERT ON license_seats "
        "FOR EACH ROW EXECUTE FUNCTION af_license_seat_guard()"
    )
    for table in ("maintenance_records", "license_seats"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING (tenant_id = {_TENANT}) WITH CHECK (tenant_id = {_TENANT})"
        )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON maintenance_records, license_seats TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP TABLE license_seats")
    op.execute("DROP FUNCTION af_license_seat_guard()")
    op.execute("DROP TABLE maintenance_records")
    op.execute("DROP TYPE maintenance_kind")
