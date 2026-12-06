"""Operator-only tenant provisioning (runs with the owner role, never from the API)."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from assetflow.modules.identity.passwords import PasswordService
from assetflow.modules.identity.persistence import Tenant, User
from assetflow.platform.db.uow import UnitOfWork
from assetflow.platform.ids import new_id
from assetflow.platform.principal import Role


async def provision_tenant(
    owner_engine: AsyncEngine,
    passwords: PasswordService,
    *,
    slug: str,
    name: str,
    admin_email: str,
    admin_password: str,
    admin_name: str = "Administrator",
) -> tuple[UUID, UUID]:
    tenant_id = new_id()
    password_hash = await passwords.hash(admin_password)
    async with UnitOfWork(owner_engine, tenant_id) as uow:
        uow.session.add(Tenant(id=tenant_id, slug=slug, name=name))
        await uow.session.flush()
        admin = User(
            tenant_id=tenant_id,
            email=admin_email,
            password_hash=password_hash,
            display_name=admin_name,
            role=Role.ADMIN,
        )
        uow.session.add(admin)
        await uow.session.flush()
        return tenant_id, admin.id
