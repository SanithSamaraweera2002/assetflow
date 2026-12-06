"""RFC 9457 problem details: one error shape for every non-2xx response."""

from http import HTTPStatus
from typing import Any, cast

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"
PROBLEM_BASE = "https://assetflow.dev/problems/"

log = structlog.get_logger()


class ProblemError(HTTPException):
    """Raise anywhere to return a problem document with a stable machine-readable code."""

    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str | None = None,
        *,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status, detail=detail or title, headers=headers)
        self.code = code
        self.title = title
        self.extra = extra or {}


def _request_id(request: Request | None) -> str | None:
    if request is None:
        return None
    value = request.scope.get("state", {}).get("request_id")
    return value if isinstance(value, str) else None


def problem_response(
    *,
    status: int,
    code: str,
    title: str,
    detail: str | None = None,
    request: Request | None = None,
    extra: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"{PROBLEM_BASE}{code.replace('.', '/').replace('_', '-')}",
        "title": title,
        "status": status,
        "code": code,
    }
    if detail:
        body["detail"] = detail
    if request is not None:
        body["instance"] = request.url.path
    request_id = _request_id(request)
    if request_id:
        body["request_id"] = request_id
    body.update(extra or {})
    return JSONResponse(body, status_code=status, headers=headers, media_type=PROBLEM_JSON)


async def _problem_handler(request: Request, exc: Exception) -> JSONResponse:
    exc = cast("ProblemError", exc)
    return problem_response(
        status=exc.status_code,
        code=exc.code,
        title=exc.title,
        detail=exc.detail if exc.detail != exc.title else None,
        request=request,
        extra=exc.extra,
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _http_handler(request: Request, exc: Exception) -> JSONResponse:
    exc = cast("StarletteHTTPException", exc)
    phrase = HTTPStatus(exc.status_code).phrase
    return problem_response(
        status=exc.status_code,
        code=f"http.{exc.status_code}",
        title=phrase,
        detail=exc.detail if exc.status_code < 500 and exc.detail != phrase else None,
        request=request,
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _validation_handler(request: Request, exc: Exception) -> JSONResponse:
    exc = cast("RequestValidationError", exc)
    errors = [
        {
            "source": str(err["loc"][0]),
            "pointer": "/" + "/".join(str(part) for part in err["loc"][1:]),
            "message": err["msg"],
        }
        for err in exc.errors()
    ]
    return problem_response(
        status=422,
        code="request.validation_failed",
        title="Request validation failed",
        request=request,
        extra={"errors": errors},
    )


async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_exception", exc_info=exc)
    return problem_response(
        status=500, code="server.internal_error", title="Internal server error", request=request
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ProblemError, _problem_handler)
    app.add_exception_handler(StarletteHTTPException, _http_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(Exception, _unhandled_handler)
