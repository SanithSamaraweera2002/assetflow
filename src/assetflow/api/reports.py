"""Report endpoints: read-only aggregates, cacheable by clients via ETag."""

import hashlib
from collections.abc import Awaitable, Callable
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


def render(payload: Any) -> bytes:
    adapter: TypeAdapter[Any] = TypeAdapter(
        list[Any] if isinstance(payload, list) else type(payload)
    )
    return adapter.dump_json(payload)


def respond(request: Request, body: bytes) -> Response:
    """JSON with a content-hash ETag; honours If-None-Match so dashboards can poll cheaply."""
    etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=30"}
    if request.headers.get("If-None-Match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


async def cached(
    request: Request,
    principal: Principal,
    name: str,
    params: dict[str, Any],
    compute: Callable[[], Awaitable[Any]],
) -> Response:
    """Serve a report from Redis when possible; the key's tenant is the caller's, never input."""

    async def body() -> bytes:
        return render(await compute())

    cache = get_container(request).report_cache
    return respond(request, await cache.get_or_compute(principal.tenant_id, name, params, body))


def _today() -> date:
    return datetime.now(UTC).date()


@router.get(
    "/asset-state-counts", operation_id="reports_asset_state_counts", **secured(Action.REPORT_READ)
)
async def asset_state_counts(request: Request, principal: Caller) -> Response:
    reports = get_container(request).reports
    return await cached(
        request,
        principal,
        "asset-state-counts",
        {},
        lambda: reports.asset_state_counts(principal.tenant_id),
    )


@router.get("/ticket-volume", operation_id="reports_ticket_volume", **secured(Action.REPORT_READ))
async def ticket_volume(
    request: Request, query: Annotated[VolumeQuery, Query()], principal: Caller
) -> Response:
    start, end = query.start or _today(), query.end or _today()  # the validator fills both
    reports = get_container(request).reports
    return await cached(
        request,
        principal,
        "ticket-volume",
        {"from": start.isoformat(), "to": end.isoformat()},
        lambda: reports.ticket_volume(principal.tenant_id, start, end),
    )


@router.get("/sla", operation_id="reports_sla", **secured(Action.REPORT_READ))
async def sla(request: Request, principal: Caller) -> Response:
    reports = get_container(request).reports
    return await cached(request, principal, "sla", {}, lambda: reports.sla(principal.tenant_id))


@router.get("/mttr", operation_id="reports_mttr", **secured(Action.REPORT_READ))
async def mttr(request: Request, principal: Caller) -> Response:
    reports = get_container(request).reports
    return await cached(request, principal, "mttr", {}, lambda: reports.mttr(principal.tenant_id))


@router.get(
    "/warranty-forecast", operation_id="reports_warranty_forecast", **secured(Action.REPORT_READ)
)
async def warranty_forecast(
    request: Request, query: Annotated[WarrantyQuery, Query()], principal: Caller
) -> Response:
    reports = get_container(request).reports
    as_of = query.as_of or _today()
    return await cached(
        request,
        principal,
        "warranty-forecast",
        {"as_of": as_of.isoformat(), "months": query.months},
        lambda: reports.warranty_forecast(principal.tenant_id, as_of, query.months),
    )


@router.get("/utilisation", operation_id="reports_utilisation", **secured(Action.REPORT_READ))
async def utilisation(request: Request, principal: Caller) -> Response:
    reports = get_container(request).reports
    return await cached(
        request, principal, "utilisation", {}, lambda: reports.utilisation(principal.tenant_id)
    )


@router.get("/depreciation", operation_id="reports_depreciation", **secured(Action.REPORT_FINANCE))
async def depreciation(
    request: Request, query: Annotated[AsOfQuery, Query()], principal: Caller
) -> Response:
    reports = get_container(request).reports
    as_of = query.as_of or _today()
    return await cached(
        request,
        principal,
        "depreciation",
        {"as_of": as_of.isoformat()},
        lambda: reports.depreciation(principal.tenant_id, as_of),
    )
