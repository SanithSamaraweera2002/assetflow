"""Authentication endpoints: login, refresh (cookie), logout, JWKS, current user."""

import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from assetflow.api.deps import (
    client_ip,
    csrf_guard,
    current_principal,
    enforce_rate_limit,
    get_container,
    public,
    secured,
)
from assetflow.api.errors import auth_problem
from assetflow.api.schemas import LoginRequest, TokenResponse, UserOut
from assetflow.container import Container
from assetflow.modules.identity.api import AuthError, SessionTokens
from assetflow.platform.errors import ProblemError
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1", tags=["auth"])

COOKIE_NAME = "af_refresh"
COOKIE_PATH = "/api/v1/auth"


def _token_response(session: SessionTokens) -> TokenResponse:
    return TokenResponse(
        access_token=session.access_token,
        expires_in=session.expires_in,
        user=UserOut.from_view(session.user),
    )


def _set_refresh_cookie(response: Response, session: SessionTokens, container: Container) -> None:
    response.set_cookie(
        COOKIE_NAME,
        session.refresh_token,
        max_age=container.settings.refresh_token_ttl_s,
        httponly=True,
        secure=container.settings.cookie_secure,
        samesite="strict",
        path=COOKIE_PATH,
    )
    response.headers["Cache-Control"] = "no-store"


@router.post("/auth/login", response_model=TokenResponse, operation_id="auth_login", **public())
async def login(body: LoginRequest, request: Request, response: Response) -> TokenResponse:
    container = get_container(request)
    await enforce_rate_limit(
        container,
        response,
        f"login:ip:{client_ip(request)}",
        limit=container.settings.login_ip_limit_per_min,
        window_s=60,
        fail_closed=True,
    )
    identity = hashlib.sha256(f"{body.tenant}:{body.email}".encode()).hexdigest()[:32]
    await enforce_rate_limit(
        container,
        None,
        f"login:id:{identity}",
        limit=container.settings.login_identity_limit_per_min,
        window_s=60,
        fail_closed=True,
    )
    session = await container.auth.login(body.tenant, body.email, body.password)
    _set_refresh_cookie(response, session, container)
    return _token_response(session)


@router.post(
    "/auth/refresh",
    response_model=TokenResponse,
    operation_id="auth_refresh",
    dependencies=[Depends(csrf_guard)],
    **public(),
)
async def refresh(request: Request, response: Response) -> TokenResponse | JSONResponse:
    container = get_container(request)
    await enforce_rate_limit(
        container,
        response,
        f"refresh:ip:{client_ip(request)}",
        limit=container.settings.refresh_ip_limit_per_min,
        window_s=60,
        fail_closed=True,
    )
    raw = request.cookies.get(COOKIE_NAME)
    if raw is None:
        raise ProblemError(
            401,
            "auth.invalid_token",
            "Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        session = await container.auth.refresh(raw)
    except AuthError as exc:
        problem = auth_problem(request, exc)
        if exc.code != "auth.refresh_in_progress":
            problem.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
        return problem
    _set_refresh_cookie(response, session, container)
    return _token_response(session)


@router.post(
    "/auth/logout",
    status_code=204,
    operation_id="auth_logout",
    dependencies=[Depends(csrf_guard)],
    **public(),
)
async def logout(request: Request) -> Response:
    container = get_container(request)
    raw = request.cookies.get(COOKIE_NAME)
    if raw is not None:
        await container.auth.logout(raw)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/auth/jwks", operation_id="auth_jwks", **public())
async def jwks(request: Request, response: Response) -> dict[str, list[dict[str, str]]]:
    response.headers["Cache-Control"] = "public, max-age=300"
    return get_container(request).tokens.jwks()


@router.get("/me", response_model=UserOut, operation_id="me_get", **secured(Action.ME_READ))
async def me(
    request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> UserOut:
    view = await get_container(request).users.get(principal.tenant_id, principal.user_id)
    return UserOut.from_view(view)
