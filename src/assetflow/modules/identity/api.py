"""Public interface of the identity module (all that other layers may import)."""

from assetflow.modules.identity.domain import (
    AuthError,
    EmailTakenError,
    InvalidCredentialsError,
    InvalidTokenError,
    NotFoundError,
    RefreshInProgressError,
    StaleVersionError,
    TokenReuseDetectedError,
)
from assetflow.modules.identity.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PasswordService,
)
from assetflow.modules.identity.provisioning import provision_tenant
from assetflow.modules.identity.service import AuthService, SessionTokens, UserService, UserView
from assetflow.modules.identity.teams import (
    InvalidMemberError,
    TeamNameTakenError,
    TeamService,
    TeamView,
)
from assetflow.modules.identity.tokens import TokenService

__all__ = [
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "AuthError",
    "AuthService",
    "EmailTakenError",
    "InvalidCredentialsError",
    "InvalidMemberError",
    "InvalidTokenError",
    "NotFoundError",
    "PasswordService",
    "RefreshInProgressError",
    "SessionTokens",
    "StaleVersionError",
    "TeamNameTakenError",
    "TeamService",
    "TeamView",
    "TokenReuseDetectedError",
    "TokenService",
    "UserService",
    "UserView",
    "provision_tenant",
]
