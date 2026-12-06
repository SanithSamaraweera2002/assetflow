"""Composition root: wires settings and connections into services (knows every module)."""

from dataclasses import dataclass

from assetflow.modules.identity.api import AuthService, PasswordService, TokenService, UserService
from assetflow.platform.config import Settings
from assetflow.platform.db.uow import UowFactory, make_uow_factory
from assetflow.platform.pagination import CursorCodec
from assetflow.platform.ratelimit import RateLimiter
from assetflow.platform.resources import Resources


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    resources: Resources
    uow_factory: UowFactory
    auth: AuthService
    users: UserService
    tokens: TokenService
    cursors: CursorCodec
    limiter: RateLimiter


def build_container(settings: Settings, resources: Resources) -> Container:
    uow_factory = make_uow_factory(resources.engine)
    passwords = PasswordService(
        time_cost=settings.argon2_time_cost,
        memory_kib=settings.argon2_memory_kib,
        parallelism=settings.argon2_parallelism,
        concurrency=settings.hash_concurrency,
    )
    tokens = TokenService(
        private_key_pem=settings.jwt_private_key_pem.get_secret_value(),
        active_kid=settings.jwt_active_kid,
        retiring_public_keys_pem=settings.jwt_retiring_public_keys,
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        ttl_s=settings.access_token_ttl_s,
    )
    cursors = CursorCodec(settings.cursor_hmac_key.get_secret_value().encode())
    return Container(
        settings=settings,
        resources=resources,
        uow_factory=uow_factory,
        auth=AuthService(
            uow_factory=uow_factory,
            passwords=passwords,
            tokens=tokens,
            refresh_ttl_s=settings.refresh_token_ttl_s,
            reuse_grace_s=settings.refresh_reuse_grace_s,
        ),
        users=UserService(uow_factory=uow_factory, passwords=passwords, cursors=cursors),
        tokens=tokens,
        cursors=cursors,
        limiter=RateLimiter(resources.redis),
    )
