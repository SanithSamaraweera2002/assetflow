"""Audit endpoints: read the trail and verify the hash chain (admin, auditor)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from assetflow.api.deps import current_principal, get_container, secured
from assetflow.api.schemas import AuditEntryOut, AuditQuery, VerifyOut, VerifyQuery
from assetflow.platform.pagination import Page
from assetflow.platform.policy import Action
from assetflow.platform.principal import Principal

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


@router.get(
    "", response_model=Page[AuditEntryOut], operation_id="audit_list", **secured(Action.AUDIT_LIST)
)
async def list_audit(
    request: Request,
    query: Annotated[AuditQuery, Query()],
    principal: Annotated[Principal, Depends(current_principal)],
) -> Page[AuditEntryOut]:
    entries, next_cursor = await get_container(request).audit.list(
        principal.tenant_id,
        descending=query.sort.startswith("-"),
        cursor=query.cursor,
        limit=query.limit,
        resource_type=query.resource_type,
        resource_id=query.resource_id,
    )
    return Page[AuditEntryOut](
        items=[AuditEntryOut.model_validate(e, from_attributes=True) for e in entries],
        next_cursor=next_cursor,
    )


@router.get(
    "/verify", response_model=VerifyOut, operation_id="audit_verify", **secured(Action.AUDIT_VERIFY)
)
async def verify_audit(
    request: Request,
    query: Annotated[VerifyQuery, Query()],
    principal: Annotated[Principal, Depends(current_principal)],
) -> VerifyOut:
    result = await get_container(request).audit.verify(
        principal.tenant_id, from_seq=query.from_seq, to_seq=query.to_seq
    )
    return VerifyOut(
        ok=result.ok,
        checked=result.checked,
        first_broken_seq=result.first_broken_seq,
        reason=result.reason,
    )
