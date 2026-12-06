"""Request dependencies: authentication, authorisation (policy), rate limiting, CSRF guard."""

import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, Request, Response

from assetflow.container import Container
from assetflow.modules.identity.api import InvalidTokenError
from assetflow.platform.errors import ProblemError
from assetflow.platform.idempotency import IdempotencyRequest, hash_request
from assetflow.platform.policy import RULES, Action, can
from assetflow.platform.principal import Principal
from assetflow.platform.ratelimit import RateLimiterUnavailableError, RateLimitResult

CSRF_HEADER = "X-AF-CSRF"


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_headers(result: RateLimitResult) -> dict[str, str]:
    return {
        "RateLimit-Limit": str(result.limit),
        "RateLimit-Remaining": str(result.remaining),
        "RateLimit-Reset": str(result.reset_s),
    }


async def enforce_rate_limit(
    container: Container,
    response: Response | None,
    key: str,
    *,
    limit: int,
    window_s: int,
    fail_closed: bool,
) -> None:
    try:
        result = await container.limiter.hit(key, limit=limit, window_s=window_s)
    except RateLimiterUnavailableError:
        if fail_closed:
            raise ProblemError(
                503,
                "rate_limit.unavailable",
                "Service temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        return
    if not result.allowed:
        raise ProblemError(
            429,
            "rate_limit.exceeded",
            "Too many requests",
            headers={**_rate_headers(result), "Retry-After": str(result.reset_s)},
        )
    if response is not None:
        response.headers.update(_rate_headers(result))


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ProblemError(
            401,
            "auth.missing_token",
            "Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


def require(action: Action) -> Callable[[Request, Response], Awaitable[Principal]]:
    """Authenticate, rate-limit, then authorise. Every protected route declares exactly one."""

    async def dependency(request: Request, response: Response) -> Principal:
        container = get_container(request)
        try:
            principal = container.tokens.verify(_bearer_token(request))
        except InvalidTokenError:
            raise ProblemError(
                401,
                "auth.invalid_token",
                "Invalid or expired token",
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            ) from None
        await enforce_rate_limit(
            container,
            response,
            f"user:{principal.user_id}",
            limit=container.settings.user_limit_per_min,
            window_s=60,
            fail_closed=False,
        )
        owner_id = _uuid_or_none(request.path_params.get("user_id"))
        if not can(principal, action, owner_id=owner_id):
            raise ProblemError(403, "auth.forbidden", "Forbidden", "Not permitted for your role.")
        if RULES[action].privileged:
            try:
                await container.users.assert_principal_current(principal)
            except InvalidTokenError:
                raise ProblemError(
                    401,
                    "auth.invalid_token",
                    "Invalid or expired token",
                    headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
                ) from None
        request.state.principal = principal
        return principal

    return dependency


def _uuid_or_none(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value is not None else None
    except ValueError:
        return None


_IF_MATCH = re.compile(r'"v(\d{1,9})"')


def set_etag(response: Response, version: int) -> None:
    response.headers["ETag"] = f'"v{version}"'


def expected_version(request: Request) -> int:
    """Parse the required If-Match header (428 missing, 400 malformed)."""
    raw = request.headers.get("if-match")
    if raw is None:
        raise ProblemError(
            428,
            "request.precondition_required",
            "Precondition required",
            "Send the current ETag in the If-Match header.",
        )
    match = _IF_MATCH.fullmatch(raw.strip())
    if match is None:
        raise ProblemError(400, "request.invalid_if_match", "Invalid If-Match header")
    return int(match[1])


def idempotency_request(request: Request, body: Any) -> IdempotencyRequest | None:
    raw = request.headers.get("idempotency-key")
    if raw is None:
        return None
    try:
        key = UUID(raw.strip())
    except ValueError:
        raise ProblemError(
            400, "request.invalid_idempotency_key", "Idempotency-Key must be a UUID"
        ) from None
    return IdempotencyRequest(key, hash_request(request.method, request.url.path, body))


def current_principal(request: Request) -> Principal:
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):  # a route forgot secured(); fail closed
        raise ProblemError(401, "auth.missing_token", "Authentication required")
    return principal


def secured(action: Action) -> dict[str, Any]:
    """Route kwargs: dependency + OpenAPI extension read by the authorisation-matrix test."""
    return {
        "dependencies": [Depends(require(action))],
        "openapi_extra": {"x-required-action": action.value},
    }


def public() -> dict[str, Any]:
    return {"openapi_extra": {"x-required-action": "public"}}


def csrf_guard(request: Request) -> None:
    """Cookie-authenticated endpoints need a custom header and a trusted Origin (if sent)."""
    if request.headers.get(CSRF_HEADER) != "1":
        raise ProblemError(403, "auth.csrf_failed", "Forbidden", "Missing CSRF header.")
    origin = request.headers.get("origin")
    if origin is not None:
        parts = urlsplit(origin)
        normalized = f"{parts.scheme}://{parts.netloc}"
        same_origin = parts.netloc == request.headers.get("host")  # SPA served beside the API
        if not same_origin and normalized not in get_container(request).settings.cors_origins:
            raise ProblemError(403, "auth.csrf_failed", "Forbidden", "Untrusted origin.")
