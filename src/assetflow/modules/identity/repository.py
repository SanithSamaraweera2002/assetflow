"""Queries for identity tables. All run inside a tenant-bound transaction (RLS)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, text, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetflow.modules.identity.domain import EmailTakenError
from assetflow.modules.identity.persistence import RefreshToken, User
from assetflow.platform.principal import Role


async def resolve_tenant(session: AsyncSession, slug: str) -> UUID | None:
    result = await session.execute(text("SELECT af_resolve_tenant(:slug)"), {"slug": slug})
    value = result.scalar_one()
    return value if isinstance(value, UUID) else None


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        result = await self._session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def add(
        self,
        *,
        tenant_id: UUID,
        email: str,
        password_hash: str,
        display_name: str,
        role: Role,
    ) -> User:
        user = User(
            tenant_id=tenant_id,
            email=email,
            password_hash=password_hash,
            display_name=display_name,
            role=role,
        )
        self._session.add(user)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            if "uq_users_tenant_id_email" in str(exc.orig) or "users_tenant_id_email_key" in str(
                exc.orig
            ):
                raise EmailTakenError from exc
            raise
        await self._session.refresh(user)
        return user

    async def update_password_hash(self, user_id: UUID, password_hash: str) -> None:
        await self._session.execute(
            update(User).where(User.id == user_id).values(password_hash=password_hash)
        )

    async def update_with_version(
        self, user_id: UUID, expected_version: int, changes: dict[str, object], *, bump_tokens: bool
    ) -> User | None:
        values: dict[str, object] = {
            **changes,
            "version": User.version + 1,
            "updated_at": text("now()"),
        }
        if bump_tokens:
            values["token_version"] = User.token_version + 1
        result = await self._session.execute(
            update(User)
            .where(User.id == user_id, User.version == expected_version)
            .values(**values)
            .returning(User)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def list_page(
        self,
        *,
        descending: bool,
        after: tuple[datetime, UUID] | None,
        limit: int,
        role: Role | None,
        is_active: bool | None,
    ) -> list[User]:
        stmt = select(User)
        if role is not None:
            stmt = stmt.where(User.role == role)
        if is_active is not None:
            stmt = stmt.where(User.is_active == is_active)
        key = tuple_(User.created_at, User.id)
        if after is not None:
            stmt = stmt.where(key < after if descending else key > after)
        order = (
            (User.created_at.desc(), User.id.desc()) if descending else (User.created_at, User.id)
        )
        result = await self._session.execute(stmt.order_by(*order).limit(limit))
        return list(result.scalars())


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(
        self,
        *,
        tenant_id: UUID,
        user_id: UUID,
        family_id: UUID,
        parent_id: UUID | None,
        token_hash: bytes,
        issued_at: datetime,
        expires_at: datetime,
    ) -> RefreshToken:
        token = RefreshToken(
            tenant_id=tenant_id,
            user_id=user_id,
            family_id=family_id,
            parent_id=parent_id,
            token_hash=token_hash,
            issued_at=issued_at,
            expires_at=expires_at,
        )
        self._session.add(token)
        await self._session.flush()
        return token

    async def get_by_hash_for_update(self, token_hash: bytes) -> RefreshToken | None:
        result = await self._session.execute(
            select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        )
        return result.scalar_one_or_none()

    async def mark_used(self, token_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(RefreshToken).where(RefreshToken.id == token_id).values(used_at=now)
        )

    async def revoke_family(self, family_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def revoke_all_for_user(self, user_id: UUID, now: datetime) -> None:
        await self._session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
