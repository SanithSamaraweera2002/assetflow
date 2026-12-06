"""Use cases: login, refresh rotation with reuse detection, logout, user management."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from assetflow.modules.identity.domain import (
    AuthError,
    InvalidCredentialsError,
    InvalidTokenError,
    NotFoundError,
    RefreshInProgressError,
    StaleVersionError,
    TokenReuseDetectedError,
    hash_refresh_token,
    new_refresh_token,
    parse_refresh_token,
)
from assetflow.modules.identity.passwords import PasswordService
from assetflow.modules.identity.persistence import User
from assetflow.modules.identity.repository import (
    RefreshTokenRepository,
    UserRepository,
    resolve_tenant,
)
from assetflow.modules.identity.tokens import TokenService
from assetflow.platform.db.uow import UnitOfWork, UowFactory
from assetflow.platform.ids import new_id
from assetflow.platform.pagination import CursorCodec, InvalidCursorError, fingerprint
from assetflow.platform.principal import Principal, Role

Clock = Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class UserView:
    id: UUID
    tenant_id: UUID
    email: str
    display_name: str
    role: Role
    is_active: bool
    version: int
    created_at: datetime
    updated_at: datetime


def to_view(user: User) -> UserView:
    return UserView(
        id=user.id,
        tenant_id=user.tenant_id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
        version=user.version,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


@dataclass(frozen=True, slots=True)
class SessionTokens:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    user: UserView


class AuthService:
    def __init__(
        self,
        *,
        uow_factory: UowFactory,
        passwords: PasswordService,
        tokens: TokenService,
        refresh_ttl_s: int,
        reuse_grace_s: int,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self._uow = uow_factory
        self._passwords = passwords
        self._tokens = tokens
        self._refresh_ttl = timedelta(seconds=refresh_ttl_s)
        self._grace = timedelta(seconds=reuse_grace_s)
        self._clock = clock

    async def login(self, tenant_slug: str, email: str, password: str) -> SessionTokens:
        async with self._uow(None) as uow:
            tenant_id = await resolve_tenant(uow.session, tenant_slug)
        if tenant_id is None:
            await self._passwords.verify_dummy(password)
            raise InvalidCredentialsError

        async with self._uow(tenant_id) as uow:
            user = await UserRepository(uow.session).get_by_email(email)
        if user is None or not user.is_active:
            await self._passwords.verify_dummy(password)
            raise InvalidCredentialsError
        if not await self._passwords.verify(user.password_hash, password):
            raise InvalidCredentialsError

        new_hash = (
            await self._passwords.hash(password)
            if self._passwords.needs_rehash(user.password_hash)
            else None
        )
        async with self._uow(tenant_id) as uow:
            if new_hash is not None:
                await UserRepository(uow.session).update_password_hash(user.id, new_hash)
            return await self._open_session(uow, user, family_id=new_id(), parent_id=None)

    async def refresh(self, raw_token: str) -> SessionTokens:
        tenant_id = parse_refresh_token(raw_token)
        token_hash = hash_refresh_token(raw_token)
        failure: AuthError | None = None
        result: SessionTokens | None = None
        now = self._clock()

        # Failures are recorded and raised *after* the block so the revocation commits.
        async with self._uow(tenant_id) as uow:
            tokens = RefreshTokenRepository(uow.session)
            stored = await tokens.get_by_hash_for_update(token_hash)
            if stored is None or stored.revoked_at is not None or stored.expires_at <= now:
                failure = InvalidTokenError()
            elif stored.used_at is not None:
                if now - stored.used_at <= self._grace:
                    failure = RefreshInProgressError()
                else:  # a rotated token came back after the grace window: assume theft
                    await tokens.revoke_family(stored.family_id, now)
                    failure = TokenReuseDetectedError()
            else:
                user = await UserRepository(uow.session).get(stored.user_id)
                if user is None or not user.is_active:
                    await tokens.revoke_family(stored.family_id, now)
                    failure = InvalidTokenError()
                else:
                    await tokens.mark_used(stored.id, now)
                    result = await self._open_session(
                        uow, user, family_id=stored.family_id, parent_id=stored.id
                    )
        if failure is not None:
            raise failure
        if result is None:  # pragma: no cover - unreachable by construction
            raise InvalidTokenError
        return result

    async def logout(self, raw_token: str) -> None:
        try:
            tenant_id = parse_refresh_token(raw_token)
        except InvalidTokenError:
            return
        async with self._uow(tenant_id) as uow:
            tokens = RefreshTokenRepository(uow.session)
            stored = await tokens.get_by_hash_for_update(hash_refresh_token(raw_token))
            if stored is not None:
                await tokens.revoke_family(stored.family_id, self._clock())

    async def _open_session(
        self, uow: UnitOfWork, user: User, *, family_id: UUID, parent_id: UUID | None
    ) -> SessionTokens:
        now = self._clock()
        raw = new_refresh_token(user.tenant_id)
        expires_at = now + self._refresh_ttl
        await RefreshTokenRepository(uow.session).add(
            tenant_id=user.tenant_id,
            user_id=user.id,
            family_id=family_id,
            parent_id=parent_id,
            token_hash=hash_refresh_token(raw),
            issued_at=now,
            expires_at=expires_at,
        )
        access = self._tokens.issue(
            user_id=user.id,
            tenant_id=user.tenant_id,
            role=user.role,
            token_version=user.token_version,
        )
        return SessionTokens(
            access_token=access,
            expires_in=self._tokens.ttl_s,
            refresh_token=raw,
            refresh_expires_at=expires_at,
            user=to_view(user),
        )


class UserService:
    def __init__(
        self,
        *,
        uow_factory: UowFactory,
        passwords: PasswordService,
        cursors: CursorCodec,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self._uow = uow_factory
        self._passwords = passwords
        self._cursors = cursors
        self._clock = clock

    async def create(
        self, tenant_id: UUID, *, email: str, password: str, display_name: str, role: Role
    ) -> UserView:
        password_hash = await self._passwords.hash(password)
        async with self._uow(tenant_id) as uow:
            user = await UserRepository(uow.session).add(
                tenant_id=tenant_id,
                email=email,
                password_hash=password_hash,
                display_name=display_name,
                role=role,
            )
            return to_view(user)

    async def get(self, tenant_id: UUID, user_id: UUID) -> UserView:
        async with self._uow(tenant_id) as uow:
            user = await UserRepository(uow.session).get(user_id)
        if user is None:
            raise NotFoundError
        return to_view(user)

    async def list(
        self,
        tenant_id: UUID,
        *,
        descending: bool,
        cursor: str | None,
        limit: int,
        role: Role | None,
        is_active: bool | None,
    ) -> tuple[list[UserView], str | None]:
        query = fingerprint(
            resource="users", desc=descending, role=role.value if role else None, active=is_active
        )
        after: tuple[datetime, UUID] | None = None
        if cursor is not None:
            values = self._cursors.decode(cursor, query=query)
            try:
                after = (datetime.fromisoformat(values[0]), UUID(values[1]))
            except (IndexError, ValueError) as exc:
                raise InvalidCursorError("malformed cursor values") from exc
        async with self._uow(tenant_id) as uow:
            rows = await UserRepository(uow.session).list_page(
                descending=descending, after=after, limit=limit + 1, role=role, is_active=is_active
            )
        page, extra = rows[:limit], rows[limit:]
        next_cursor = (
            self._cursors.encode(
                query=query, values=[page[-1].created_at.isoformat(), str(page[-1].id)]
            )
            if extra
            else None
        )
        return [to_view(u) for u in page], next_cursor

    async def update(
        self, tenant_id: UUID, user_id: UUID, *, expected_version: int, changes: dict[str, object]
    ) -> UserView:
        deactivating = changes.get("is_active") is False
        bump = deactivating or "role" in changes
        async with self._uow(tenant_id) as uow:
            users = UserRepository(uow.session)
            user = await users.update_with_version(
                user_id, expected_version, changes, bump_tokens=bump
            )
            if user is None:
                existing = await users.get(user_id)
                if existing is None:
                    raise NotFoundError
                raise StaleVersionError
            if deactivating:
                await RefreshTokenRepository(uow.session).revoke_all_for_user(
                    user_id, self._clock()
                )
            return to_view(user)

    async def assert_principal_current(self, principal: Principal) -> None:
        """Privileged routes re-check the DB so revoked or demoted users lose access at once."""
        async with self._uow(principal.tenant_id) as uow:
            user = await UserRepository(uow.session).get(principal.user_id)
        if (
            user is None
            or not user.is_active
            or user.token_version != principal.token_version
            or user.role != principal.role
        ):
            raise InvalidTokenError
