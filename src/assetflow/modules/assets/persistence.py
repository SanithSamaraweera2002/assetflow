"""ORM tables owned by the assets module (schema is created by Alembic)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Date, DateTime, Integer, Numeric, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from assetflow.modules.assets.domain import AssetState, AssetType
from assetflow.platform.db.base import Base

_NOW = text("now()")
_UUID_DEFAULT = text("uuidv7()")


def _enum[E: AssetType | AssetState](cls: type[E], name: str) -> SAEnum:
    return SAEnum(cls, name=name, values_callable=lambda e: [m.value for m in e], create_type=False)


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    type: Mapped[AssetType] = mapped_column(_enum(AssetType, "asset_type"))
    tag: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    serial: Mapped[str | None] = mapped_column(Text)
    state: Mapped[AssetState] = mapped_column(
        _enum(AssetState, "asset_state"), server_default=text("'procured'")
    )
    purchase_date: Mapped[date] = mapped_column(Date)
    purchase_cost: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    salvage_value: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default=text("0"))
    useful_life_months: Mapped[int] = mapped_column(Integer)
    warranty_end: Mapped[date | None] = mapped_column(Date)
    license_seats: Mapped[int | None] = mapped_column(Integer)
    disposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class AssetStateHistory(Base):
    __tablename__ = "asset_state_history"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    asset_id: Mapped[UUID]
    from_state: Mapped[AssetState | None] = mapped_column(_enum(AssetState, "asset_state"))
    to_state: Mapped[AssetState] = mapped_column(_enum(AssetState, "asset_state"))
    actor_id: Mapped[UUID]
    reason: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class Assignment(Base):
    __tablename__ = "assignments"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=_UUID_DEFAULT)
    tenant_id: Mapped[UUID]
    asset_id: Mapped[UUID]
    user_id: Mapped[UUID]
    assigned_by: Mapped[UUID]
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
