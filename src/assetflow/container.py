"""Composition root: wires settings and connections into services (knows every module)."""

from dataclasses import dataclass
from uuid import UUID

from assetflow.modules.assets.api import AssetService, MaintenanceService, SeatService
from assetflow.modules.audit.api import AuditService
from assetflow.modules.identity.api import (
    AuthService,
    NotFoundError,
    PasswordService,
    TeamService,
    TokenService,
    UserService,
)
from assetflow.modules.notifications.api import NotificationService
from assetflow.modules.reporting.api import ReportService
from assetflow.modules.sla.api import SlaService
from assetflow.modules.tickets.api import TicketService
from assetflow.modules.triage.api import GeminiProvider, TriageProvider, TriageService
from assetflow.platform.config import Settings
from assetflow.platform.db.uow import UowFactory, make_uow_factory
from assetflow.platform.pagination import CursorCodec
from assetflow.platform.principal import Role
from assetflow.platform.ratelimit import RateLimiter
from assetflow.platform.report_cache import ReportCache
from assetflow.platform.resources import Resources


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    resources: Resources
    uow_factory: UowFactory
    auth: AuthService
    users: UserService
    teams: TeamService
    assets: AssetService
    maintenance: MaintenanceService
    seats: SeatService
    audit: AuditService
    sla: SlaService
    tickets: TicketService
    notifications: NotificationService
    reports: ReportService
    report_cache: ReportCache
    triage: TriageService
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
    users = UserService(uow_factory=uow_factory, passwords=passwords, cursors=cursors)

    async def assignee_is_active(tenant_id: UUID, user_id: UUID) -> bool:
        try:
            return (await users.get(tenant_id, user_id)).is_active
        except NotFoundError:
            return False

    async def is_staff(tenant_id: UUID, user_id: UUID) -> bool:
        try:
            user = await users.get(tenant_id, user_id)
        except NotFoundError:
            return False
        return user.is_active and user.role in (Role.ADMIN, Role.TECHNICIAN)

    sla = SlaService(uow_factory=uow_factory)
    provider: TriageProvider | None = None
    if settings.triage_provider == "gemini" and settings.gemini_api_key is not None:
        provider = GeminiProvider(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_s=settings.triage_timeout_s,
            min_interval_s=settings.triage_min_interval_s,
        )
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
        users=users,
        teams=TeamService(uow_factory=uow_factory),
        assets=AssetService(
            uow_factory=uow_factory, cursors=cursors, assignee_check=assignee_is_active
        ),
        maintenance=MaintenanceService(uow_factory=uow_factory),
        seats=SeatService(uow_factory=uow_factory),
        audit=AuditService(uow_factory=uow_factory, cursors=cursors),
        sla=sla,
        tickets=TicketService(
            uow_factory=uow_factory,
            cursors=cursors,
            sla=sla,
            staff_check=is_staff,
            user_check=assignee_is_active,
        ),
        notifications=NotificationService(uow_factory=uow_factory, cursors=cursors),
        reports=ReportService(uow_factory=uow_factory),
        report_cache=ReportCache(resources.redis, ttl_s=settings.report_cache_ttl_s),
        triage=TriageService(
            uow_factory=uow_factory,
            provider=provider,
            confidence_threshold=settings.triage_confidence_threshold,
        ),
        tokens=tokens,
        cursors=cursors,
        limiter=RateLimiter(resources.redis),
    )
