"""Tenant lookup before a tenant context exists, and tenant settings."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models import Tenant
from app.services import audit
from app.services.audit import Actor


@dataclass(frozen=True)
class PublicTenant:
    id: uuid.UUID
    name: str
    slug: str
    status: str
    brand_color: str | None
    logo_url: str | None


async def find_by_slug(db: AsyncSession, slug: str) -> PublicTenant | None:
    """Resolve a workspace slug through the SECURITY DEFINER function (RLS-safe)."""
    row = (
        await db.execute(text("SELECT * FROM apuris_tenant_by_slug(:slug)"), {"slug": slug})
    ).first()
    return PublicTenant(**row._mapping) if row else None


async def get_current(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise NotFoundError("Workspace not found.")
    return tenant


async def update(
    db: AsyncSession, tenant_id: uuid.UUID, changes: dict[str, object], actor: Actor
) -> Tenant:
    tenant = await get_current(db, tenant_id)
    diff: dict[str, object] = {}
    for field, value in changes.items():
        before = getattr(tenant, field)
        if before != value:
            diff[field] = {"from": before, "to": value}
            setattr(tenant, field, value)
    if diff:
        audit.record(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action="tenant.updated",
            entity="tenant",
            entity_id=tenant_id,
            diff=diff,
        )
    await db.flush()
    return tenant
