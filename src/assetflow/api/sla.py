"""SLA configuration: the business calendar and per-priority targets."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from assetflow.api.deps import current_principal, get_container, secured
from assetflow.api.schemas import CalendarIn, CalendarOut, PoliciesIn, PolicyOut
from assetflow.modules.sla.api import PolicyView
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/sla", tags=["sla"])
Caller = Annotated[Principal, Depends(current_principal)]


@router.get(
    "/calendar",
    response_model=CalendarOut,
    operation_id="sla_calendar_get",
    **secured(Action.SLA_READ),
)
async def get_calendar(request: Request, principal: Caller) -> CalendarOut:
    view = await get_container(request).sla.get_calendar(principal.tenant_id)
    return CalendarOut.model_validate(view, from_attributes=True)


@router.put(
    "/calendar",
    response_model=CalendarOut,
    operation_id="sla_calendar_put",
    **secured(Action.SLA_WRITE),
)
async def put_calendar(body: CalendarIn, request: Request, principal: Caller) -> CalendarOut:
    view = await get_container(request).sla.put_calendar(
        principal.tenant_id,
        tz=body.tz,
        weekly_hours=body.weekly_hours,
        holidays=body.holidays,
    )
    return CalendarOut.model_validate(view, from_attributes=True)


@router.get(
    "/policies",
    response_model=list[PolicyOut],
    operation_id="sla_policies_get",
    **secured(Action.SLA_READ),
)
async def get_policies(request: Request, principal: Caller) -> list[PolicyOut]:
    views = await get_container(request).sla.get_policies(principal.tenant_id)
    return [PolicyOut.model_validate(v, from_attributes=True) for v in views]


@router.put(
    "/policies",
    response_model=list[PolicyOut],
    operation_id="sla_policies_put",
    **secured(Action.SLA_WRITE),
)
async def put_policies(body: PoliciesIn, request: Request, principal: Caller) -> list[PolicyOut]:
    views = await get_container(request).sla.put_policies(
        principal.tenant_id,
        [PolicyView(**p.model_dump()) for p in body.policies],
    )
    return [PolicyOut.model_validate(v, from_attributes=True) for v in views]
