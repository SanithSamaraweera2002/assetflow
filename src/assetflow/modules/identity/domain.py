"""Identity domain rules: refresh-token format and authentication errors (no I/O)."""

import hashlib
import secrets
from uuid import UUID


class AuthError(Exception):
    """Base for authentication failures; `code` is the stable machine-readable problem code."""

    code = "auth.error"
    message = "Authentication failed"


class InvalidCredentialsError(AuthError):
    code = "auth.invalid_credentials"
    message = "Invalid credentials"


class InvalidTokenError(AuthError):
    code = "auth.invalid_token"
    message = "Invalid or expired token"


class RefreshInProgressError(AuthError):
    code = "auth.refresh_in_progress"
    message = "This refresh token was just used; retry with the newest cookie"


class TokenReuseDetectedError(AuthError):
    code = "auth.token_reuse_detected"
    message = "Session revoked: refresh token reuse detected"


class EmailTakenError(Exception):
    """A user with this email already exists in the tenant."""


class StaleVersionError(Exception):
    """Optimistic concurrency: the stored version no longer matches the caller's."""


class NotFoundError(Exception):
    """The resource does not exist (or is not visible to the tenant)."""


def new_refresh_token(tenant_id: UUID) -> str:
    """`<tenant_id>.<256-bit secret>`: the tenant prefix lets us bind RLS before the lookup."""
    return f"{tenant_id}.{secrets.token_urlsafe(32)}"


def parse_refresh_token(raw: str) -> UUID:
    try:
        prefix, secret = raw.split(".", 1)
        if len(secret) < 32:
            raise ValueError("short secret")
        return UUID(prefix)
    except ValueError as exc:
        raise InvalidTokenError from exc


def hash_refresh_token(raw: str) -> bytes:
    return hashlib.sha256(raw.encode()).digest()
