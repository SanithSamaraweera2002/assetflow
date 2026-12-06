"""Maps domain exceptions to problem documents (routes stay free of try/except)."""

from collections.abc import Awaitable, Callable
from typing import cast

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from assetflow.modules.assets.api import (
    AssetNotAssignableError,
    AssetTagTakenError,
    IllegalTransitionError,
    InvalidAssigneeError,
    MaintenanceClosedError,
    MaintenanceNotAllowedError,
    MaintenanceOpenError,
    NoFreeSeatError,
    NotALicenseError,
    SeatAlreadyHeldError,
    SeatUserError,
    UseAssignmentCommandError,
)
from assetflow.modules.identity.api import (
    AuthError,
    EmailTakenError,
    InvalidMemberError,
    NotFoundError,
    RefreshInProgressError,
    StaleVersionError,
    TeamNameTakenError,
)
from assetflow.modules.sla.api import CalendarError
from assetflow.modules.tickets.api import (
    AssigneeRequiredError,
    FieldForbiddenError,
    IllegalTicketTransitionError,
    InvalidReferenceError,
    TicketClosedError,
    TransitionNotPermittedError,
)
from assetflow.modules.triage.api import AlreadyDecidedError
from assetflow.platform.errors import problem_response
from assetflow.platform.idempotency import IdempotencyInProgressError, IdempotencyKeyReuseError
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


async def _illegal_transition(request: Request, exc: Exception) -> JSONResponse:
    err = cast(IllegalTransitionError, exc)
    return problem_response(
        status=409,
        code="asset.illegal_transition",
        title="Illegal state transition",
        detail=f"Asset in state '{err.from_state}' cannot move to '{err.to_state}'.",
        request=request,
        extra={"allowed_transitions": [str(s) for s in err.allowed]},
    )


def _status(
    status: int, code: str, title: str, detail: str
) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
    async def handler(request: Request, _: Exception) -> JSONResponse:
        return problem_response(
            status=status, code=code, title=title, detail=detail, request=request
        )

    return handler


def _conflict(
    code: str, title: str, detail: str
) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
    async def handler(request: Request, _: Exception) -> JSONResponse:
        return problem_response(status=409, code=code, title=title, detail=detail, request=request)

    return handler


async def _invalid_assignee(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=422,
        code="asset.invalid_assignee",
        title="Invalid assignee",
        detail="The user does not exist in this tenant or is deactivated.",
        request=request,
    )


async def _key_reuse(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=422,
        code="idempotency.key_reuse",
        title="Idempotency key reused",
        detail="This Idempotency-Key was already used for a different request.",
        request=request,
    )


async def _in_progress(request: Request, _: Exception) -> JSONResponse:
    return problem_response(
        status=409,
        code="idempotency.in_progress",
        title="Request in progress",
        detail="A request with this Idempotency-Key is still being processed.",
        request=request,
        headers={"Retry-After": "1"},
    )


async def _illegal_ticket_transition(request: Request, exc: Exception) -> JSONResponse:
    err = cast(IllegalTicketTransitionError, exc)
    return problem_response(
        status=409,
        code="ticket.illegal_transition",
        title="Illegal state transition",
        detail=f"Ticket in state '{err.from_state}' cannot move to '{err.to_state}'.",
        request=request,
        extra={"allowed_transitions": [str(s) for s in err.allowed]},
    )


async def _field_forbidden(request: Request, exc: Exception) -> JSONResponse:
    err = cast(FieldForbiddenError, exc)
    return problem_response(
        status=403,
        code="ticket.field_forbidden",
        title="Forbidden",
        detail=f"Your role may not set '{err.field}'.",
        request=request,
    )


async def _invalid_reference(request: Request, exc: Exception) -> JSONResponse:
    err = cast(InvalidReferenceError, exc)
    return problem_response(
        status=422,
        code="ticket.invalid_reference",
        title="Invalid reference",
        detail=f"'{err.field}' does not refer to a valid record in this tenant.",
        request=request,
    )


async def _invalid_sla_configuration(request: Request, exc: Exception) -> JSONResponse:
    return problem_response(
        status=422,
        code="sla.invalid_configuration",
        title="Invalid SLA configuration",
        detail=str(exc),
        request=request,
    )


def install_domain_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AuthError, _auth)
    app.add_exception_handler(NotFoundError, _not_found)
    app.add_exception_handler(EmailTakenError, _email_taken)
    app.add_exception_handler(StaleVersionError, _stale)
    for exc, status, code, title, detail in (
        (
            MaintenanceOpenError,
            409,
            "maintenance.already_open",
            "Maintenance already open",
            "Close the open record for this asset first.",
        ),
        (
            MaintenanceClosedError,
            409,
            "maintenance.closed",
            "Record already closed",
            "This maintenance record was already closed.",
        ),
        (
            MaintenanceNotAllowedError,
            409,
            "asset.maintenance_not_allowed",
            "Not allowed now",
            "The asset's type or state does not allow this.",
        ),
        (
            NotALicenseError,
            409,
            "asset.not_a_license",
            "Not a licence",
            "Seats exist only on licence assets.",
        ),
        (
            NoFreeSeatError,
            409,
            "license.no_free_seat",
            "No free seat",
            "Every seat of this licence is taken.",
        ),
        (
            SeatAlreadyHeldError,
            409,
            "license.seat_already_held",
            "Seat already held",
            "This person already holds a seat.",
        ),
        (
            SeatUserError,
            422,
            "license.invalid_user",
            "Invalid user",
            "The user does not exist in this tenant or is deactivated.",
        ),
    ):
        app.add_exception_handler(exc, _status(status, code, title, detail))
    app.add_exception_handler(
        TeamNameTakenError,
        _conflict("team.name_taken", "Team name in use", "Another team has this name."),
    )
    app.add_exception_handler(
        InvalidMemberError,
        _status(
            422,
            "team.invalid_member",
            "Invalid member",
            "Only active administrators and technicians can join a team.",
        ),
    )
    app.add_exception_handler(InvalidCursorError, _cursor)
    app.add_exception_handler(IllegalTransitionError, _illegal_transition)
    app.add_exception_handler(
        UseAssignmentCommandError,
        _conflict(
            "asset.use_assignment_command",
            "Use the assignment endpoints",
            "Moving into or out of 'assigned' is done with the assignment commands.",
        ),
    )
    app.add_exception_handler(
        AssetTagTakenError,
        _conflict("asset.tag_taken", "Asset tag already in use", "Another asset has this tag."),
    )
    app.add_exception_handler(
        AssetNotAssignableError,
        _conflict(
            "asset.not_assignable", "Asset not assignable", "Licences are seat-based, not assigned."
        ),
    )
    app.add_exception_handler(InvalidAssigneeError, _invalid_assignee)
    app.add_exception_handler(IdempotencyKeyReuseError, _key_reuse)
    app.add_exception_handler(IdempotencyInProgressError, _in_progress)
    app.add_exception_handler(IllegalTicketTransitionError, _illegal_ticket_transition)
    app.add_exception_handler(FieldForbiddenError, _field_forbidden)
    app.add_exception_handler(InvalidReferenceError, _invalid_reference)
    app.add_exception_handler(CalendarError, _invalid_sla_configuration)
    app.add_exception_handler(
        AlreadyDecidedError,
        _conflict(
            "triage.already_decided",
            "Suggestion already decided",
            "This suggestion was already accepted or rejected.",
        ),
    )
    app.add_exception_handler(
        TransitionNotPermittedError,
        _status(
            403, "ticket.transition_forbidden", "Forbidden", "Your role may not make this move."
        ),
    )
    app.add_exception_handler(
        AssigneeRequiredError,
        _conflict(
            "ticket.assignee_required",
            "Assignee required",
            "Assign the ticket before starting work.",
        ),
    )
    app.add_exception_handler(
        TicketClosedError,
        _conflict("ticket.closed", "Ticket is closed", "Closed tickets cannot be changed."),
    )
