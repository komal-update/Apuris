"""Workspace settings and the audit log."""

import base64
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import literal, select, tuple_

from app.api.deps import DB, Staff, require_permission
from app.core.errors import AppError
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


def _encode_cursor(entry: AuditLog) -> str:
    raw = f"{entry.at.isoformat()}|{entry.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        at, ident = base64.urlsafe_b64decode(padded.encode()).decode().split("|", 1)
        return datetime.fromisoformat(at), uuid.UUID(ident)
    except (ValueError, UnicodeDecodeError) as exc:
        raise AppError("That page link is invalid.", code="invalid_cursor") from exc


@router.get(
    "/audit-log",
    response_model=AuditList,
    summary="Audit entries, newest first; pass next_cursor back as cursor for the next page",
)
async def list_audit_log(
    db: DB,
    _: Annotated[Staff, Depends(require_permission("audit:read"))],
    action: str | None = Query(default=None, max_length=60),
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
) -> AuditList:
    # Rows written in one transaction share `at` (now() is the transaction start), so
    # pages are cut on (at, id), never on `at` alone, or ties would be skipped.
    query = select(AuditLog).order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(limit)
    if action:
        query = query.where(AuditLog.action == action)
    if cursor:
        at, ident = _decode_cursor(cursor)
        query = query.where(tuple_(AuditLog.at, AuditLog.id) < tuple_(literal(at), literal(ident)))
    rows = list((await db.execute(query)).scalars())
    return AuditList(
        items=[AuditEntryOut.model_validate(r) for r in rows],
        next_cursor=_encode_cursor(rows[-1]) if len(rows) == limit else None,
    )
