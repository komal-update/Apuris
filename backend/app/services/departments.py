"""Departments and the mapping from raw department values in uploaded tickets."""

import uuid
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.errors import AppError, ConflictError, NotFoundError
from app.models import DatasetUpload, Department, DepartmentAlias, HistoricalTicket, User
from app.services import audit
from app.services.audit import Actor
from app.services.ingest import normalise_department

# Point each ticket at the department its raw value is aliased to (or none). Both sides
# are keys made by ingest.normalise_department in Python, so SQL never re-normalises.
# Scoped to one tenant explicitly; RLS would enforce it anyway.
_BACKFILL = text("""
    UPDATE historical_ticket h
       SET department_id = a.department_id
      FROM department_alias a
     WHERE h.tenant_id = :tid AND a.tenant_id = :tid
       AND a.raw_value = h.department_key
       AND h.department_id IS DISTINCT FROM a.department_id;
    """)
_CLEAR_UNALIASED = text("""
    UPDATE historical_ticket h
       SET department_id = NULL
     WHERE h.tenant_id = :tid AND h.department_id IS NOT NULL
       AND NOT EXISTS (
         SELECT 1 FROM department_alias a
          WHERE a.tenant_id = :tid
            AND a.raw_value = h.department_key
       );
    """)


async def backfill(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    await db.execute(_BACKFILL, {"tid": tenant_id})
    await db.execute(_CLEAR_UNALIASED, {"tid": tenant_id})


def backfill_sync(db: Session, tenant_id: uuid.UUID) -> None:
    db.execute(_BACKFILL, {"tid": tenant_id})
    db.execute(_CLEAR_UNALIASED, {"tid": tenant_id})


async def list_departments(
    db: AsyncSession,
) -> list[tuple[Department, list[str], int]]:
    departments = list((await db.execute(select(Department).order_by(Department.name))).scalars())
    aliases: dict[uuid.UUID, list[str]] = {}
    for alias in (
        await db.execute(select(DepartmentAlias).order_by(DepartmentAlias.raw_value))
    ).scalars():
        aliases.setdefault(alias.department_id, []).append(alias.raw_value)
    counts: dict[uuid.UUID | None, int] = {
        department_id: int(count)
        for department_id, count in (
            await db.execute(
                select(HistoricalTicket.department_id, func.count())
                .where(HistoricalTicket.department_id.is_not(None))
                .group_by(HistoricalTicket.department_id)
            )
        ).all()
    }
    return [(d, aliases.get(d.id, []), int(counts.get(d.id, 0))) for d in departments]


async def get(db: AsyncSession, department_id: uuid.UUID) -> Department:
    department = await db.get(Department, department_id)
    if department is None:
        raise NotFoundError("Department not found.")
    return department


async def _set_aliases(
    db: AsyncSession, tenant_id: uuid.UUID, department: Department, raw_values: list[str]
) -> None:
    wanted = {normalise_department(v) for v in raw_values if v.strip()}
    current = {
        a.raw_value: a
        for a in (
            await db.execute(
                select(DepartmentAlias).where(DepartmentAlias.department_id == department.id)
            )
        ).scalars()
    }
    for raw in set(current) - wanted:
        await db.delete(current[raw])
    taken = {
        a.raw_value: a
        for a in (
            await db.execute(select(DepartmentAlias).where(DepartmentAlias.raw_value.in_(wanted)))
        ).scalars()
    }
    for raw in wanted - set(current):
        existing = taken.get(raw)
        if existing is not None:  # an alias moves from another department to this one
            existing.department_id = department.id
        else:
            db.add(DepartmentAlias(tenant_id=tenant_id, raw_value=raw, department_id=department.id))


async def _flush_unique(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        # Only the (tenant_id, name) unique constraint means "name taken"; anything
        # else is a real bug and should surface as one.
        if "uq_department_tenant_id_name" not in str(exc.orig):
            raise
        raise ConflictError(
            "A department with that name already exists.", code="name_taken"
        ) from exc


async def create(
    db: AsyncSession, tenant_id: uuid.UUID, data: dict[str, Any], actor: Actor
) -> Department:
    aliases = data.pop("aliases", None) or []
    department = Department(id=uuid.uuid4(), tenant_id=tenant_id, **data)
    db.add(department)
    await _flush_unique(db)
    await _set_aliases(db, tenant_id, department, aliases)
    await db.flush()
    await backfill(db, tenant_id)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.department_created",
        entity="department",
        entity_id=department.id,
        diff={**data, "aliases": aliases},
    )
    return department


async def update_department(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    department_id: uuid.UUID,
    changes: dict[str, Any],
    actor: Actor,
) -> Department:
    department = await get(db, department_id)
    aliases = changes.pop("aliases", None)
    diff: dict[str, Any] = {}
    for field, value in changes.items():
        before = getattr(department, field)
        if before != value:
            diff[field] = {"from": before, "to": value}
            setattr(department, field, value)
    await _flush_unique(db)
    if aliases is not None:
        await _set_aliases(db, tenant_id, department, aliases)
        diff["aliases"] = aliases
        await db.flush()
        await backfill(db, tenant_id)
    if diff:
        audit.record(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action="onboarding.department_updated",
            entity="department",
            entity_id=department.id,
            diff=diff,
        )
    return department


async def delete_department(
    db: AsyncSession, tenant_id: uuid.UUID, department_id: uuid.UUID, actor: Actor
) -> None:
    department = await get(db, department_id)
    name = department.name
    await db.delete(department)  # aliases cascade; tickets and users become unassigned
    await db.flush()
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.department_deleted",
        entity="department",
        entity_id=department_id,
        diff={"name": name},
    )


async def merge(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    actor: Actor,
) -> Department:
    """Fold `source` into `target`: its aliases, tickets and users move; source is deleted."""
    if source_id == target_id:
        raise AppError("Choose two different departments to merge.", code="same_department")
    source = await get(db, source_id)
    target = await get(db, target_id)
    await db.execute(
        update(DepartmentAlias)
        .where(DepartmentAlias.department_id == source.id)
        .values(department_id=target.id)
    )
    await db.execute(
        update(HistoricalTicket)
        .where(HistoricalTicket.department_id == source.id)
        .values(department_id=target.id)
    )
    await db.execute(
        update(User).where(User.department_id == source.id).values(department_id=target.id)
    )
    if not target.description and source.description:
        target.description = source.description
    source_name = source.name
    await db.execute(delete(Department).where(Department.id == source.id))
    db.expunge(source)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.departments_merged",
        entity="department",
        entity_id=target.id,
        diff={"from": source_name, "into": target.name},
    )
    await db.flush()
    return target


async def prefill_from_upload(
    db: AsyncSession, tenant_id: uuid.UUID, upload_id: uuid.UUID, actor: Actor
) -> int:
    """Create a department for each raw value found in an import that isn't mapped yet.

    New departments have an empty description for the admin to fill in. Returns how
    many were created.
    """
    upload = await db.get(DatasetUpload, upload_id)
    if upload is None:
        raise NotFoundError("Upload not found.")
    report = upload.validation_report or {}
    if upload.status != "ready" or "departments" not in report:
        raise AppError("Import the upload before using its departments.", code="upload_not_ready")
    aliased = set((await db.execute(select(DepartmentAlias.raw_value))).scalars())
    by_name = {d.name.casefold(): d for d in (await db.execute(select(Department))).scalars()}
    created = 0
    for entry in report["departments"]:
        value = str(entry["value"])
        # The key comes from the full value, so it matches the tickets' keys; only the
        # department name is cut to the column's 80 characters.
        key = normalise_department(value)
        label = value[:80].strip()
        if key in aliased:
            continue
        department = by_name.get(label.casefold())
        if department is None:
            department = Department(
                id=uuid.uuid4(), tenant_id=tenant_id, name=label, description=""
            )
            db.add(department)
            by_name[label.casefold()] = department
            created += 1
            await db.flush()
        db.add(DepartmentAlias(tenant_id=tenant_id, raw_value=key, department_id=department.id))
        aliased.add(key)
    await db.flush()
    await backfill(db, tenant_id)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.departments_prefilled",
        entity="dataset_upload",
        entity_id=upload_id,
        diff={"created": created},
    )
    return created
