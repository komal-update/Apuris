"""Workspace settings and the audit log."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import DB, Staff, require_permission
from app.models import AuditLog
from app.schemas.auth import TenantOut
from app.schemas.team import AuditEntryOut, AuditList, TenantUpdate
from app.services import tenants

router = APIRouter(tags=["workspace"])


@router.get("/tenant", response_model=TenantOut, summary="The current workspace")
async def get_tenant(
    db: DB, staff: Annotated[Staff, Depends(require_permission("tenant:read"))]
) -> TenantOut:
    return TenantOut.model_validate(await tenants.get_current(db, staff.tenant.id))


@router.patch("/tenant", response_model=TenantOut, summary="Update workspace settings")
async def update_tenant(
    body: TenantUpdate,
    db: DB,
    staff: Annotated[Staff, Depends(require_permission("tenant:write"))],
) -> TenantOut:
    tenant = await tenants.update(
        db, staff.tenant.id, body.model_dump(exclude_unset=True), staff.actor
    )
    await db.commit()
    return TenantOut.model_validate(tenant)


@router.get("/audit-log", response_model=AuditList, summary="Recent audit entries, newest first")
async def list_audit_log(
    db: DB,
    _: Annotated[Staff, Depends(require_permission("audit:read"))],
    action: str | None = Query(default=None, max_length=60),
    before: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> AuditList:
    query = select(AuditLog).order_by(AuditLog.at.desc(), AuditLog.id).limit(limit)
    if action:
        query = query.where(AuditLog.action == action)
    if before:
        query = query.where(AuditLog.at < before)
    rows = (await db.execute(query)).scalars()
    return AuditList(items=[AuditEntryOut.model_validate(r) for r in rows])
