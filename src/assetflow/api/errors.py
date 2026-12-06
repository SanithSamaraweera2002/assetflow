"""Maps domain exceptions to problem documents (routes stay free of try/except)."""

from typing import cast

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from assetflow.modules.identity.api import (
    AuthError,
    EmailTakenError,
    NotFoundError,
    RefreshInProgressError,
    StaleVersionError,
)
from assetflow.platform.errors import problem_response
from assetflow.platform.pagination import InvalidCursorError


def auth_problem(request: Request, exc: AuthError) -> JSONResponse:
    status = 409 if isinstance(exc, RefreshInProgressError) else 401
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return problem_response(
        status=status, code=exc.code, title=exc.message, request=request, headers=headers
    )


async def _auth(request: Request, exc: Exception) -> JSONResponse:
    return auth_problem(request, cast(AuthError, exc))


async def _not_found(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=404, code="resource.not_found", title="Resource not found", request=request
    )


async def _email_taken(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=409,
        code="user.email_taken",
        title="Email already in use",
        detail="A user with this email already exists.",
        request=request,
    )


async def _stale(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=412,
        code="resource.stale_version",
        title="Precondition failed",
        detail="The resource changed; reload it and retry with the new ETag.",
        request=request,
    )


async def _cursor(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=400,
        code="request.invalid_cursor",
        title="Invalid cursor",
        detail="The cursor is malformed or does not match this query.",
        request=request,
    )


def install_domain_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AuthError, _auth)
    app.add_exception_handler(NotFoundError, _not_found)
    app.add_exception_handler(EmailTakenError, _email_taken)
    app.add_exception_handler(StaleVersionError, _stale)
    app.add_exception_handler(InvalidCursorError, _cursor)
