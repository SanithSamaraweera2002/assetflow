"""Report endpoints: read-only aggregates, cacheable by clients via ETag."""

import hashlib
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from assetflow.api.deps import current_principal, get_container, secured
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
Caller = Annotated[Principal, Depends(current_principal)]
MAX_RANGE_DAYS = 366


class VolumeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date | None = Field(default=None, alias="from")
    end: date | None = Field(default=None, alias="to")

    @model_validator(mode="after")
    def _range(self) -> "VolumeQuery":
        end = self.end or datetime.now(UTC).date()
        start = self.start or end - timedelta(days=29)
        if start > end or (end - start).days >= MAX_RANGE_DAYS:
            raise ValueError(
                f"'from' must not be after 'to' and span at most {MAX_RANGE_DAYS} days"
            )
        self.start, self.end = start, end
        return self


class AsOfQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = None


class WarrantyQuery(AsOfQuery):
    months: int = Field(default=12, ge=1, le=36)


def respond(request: Request, payload: Any) -> Response:
    """JSON with a content-hash ETag; honours If-None-Match so dashboards can poll cheaply."""
    body = TypeAdapter(type(payload) if not isinstance(payload, list) else list[Any]).dump_json(
        payload
    )
    etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=30"}
    if request.headers.get("If-None-Match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


def _today() -> date:
    return datetime.now(UTC).date()


@router.get(
    "/asset-state-counts", operation_id="reports_asset_state_counts", **secured(Action.REPORT_READ)
)
async def asset_state_counts(request: Request, principal: Caller) -> Response:
    rows = await get_container(request).reports.asset_state_counts(principal.tenant_id)
    return respond(request, rows)


@router.get("/ticket-volume", operation_id="reports_ticket_volume", **secured(Action.REPORT_READ))
async def ticket_volume(
    request: Request, query: Annotated[VolumeQuery, Query()], principal: Caller
) -> Response:
    start, end = query.start or _today(), query.end or _today()  # the validator fills both
    rows = await get_container(request).reports.ticket_volume(principal.tenant_id, start, end)
    return respond(request, rows)


@router.get("/sla", operation_id="reports_sla", **secured(Action.REPORT_READ))
async def sla(request: Request, principal: Caller) -> Response:
    return respond(request, await get_container(request).reports.sla(principal.tenant_id))


@router.get("/mttr", operation_id="reports_mttr", **secured(Action.REPORT_READ))
async def mttr(request: Request, principal: Caller) -> Response:
    return respond(request, await get_container(request).reports.mttr(principal.tenant_id))


@router.get(
    "/warranty-forecast", operation_id="reports_warranty_forecast", **secured(Action.REPORT_READ)
)
async def warranty_forecast(
    request: Request, query: Annotated[WarrantyQuery, Query()], principal: Caller
) -> Response:
    result = await get_container(request).reports.warranty_forecast(
        principal.tenant_id, query.as_of or _today(), query.months
    )
    return respond(request, result)


@router.get("/utilisation", operation_id="reports_utilisation", **secured(Action.REPORT_READ))
async def utilisation(request: Request, principal: Caller) -> Response:
    return respond(request, await get_container(request).reports.utilisation(principal.tenant_id))


@router.get("/depreciation", operation_id="reports_depreciation", **secured(Action.REPORT_FINANCE))
async def depreciation(
    request: Request, query: Annotated[AsOfQuery, Query()], principal: Caller
) -> Response:
    result = await get_container(request).reports.depreciation(
        principal.tenant_id, query.as_of or _today()
    )
    return respond(request, result)
