"""Company onboarding: wizard state, uploads, SLA targets, business hours, templates."""

import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, NotFoundError
from app.core.jobs import JOB_TIMEOUT_SECONDS
from app.core.storage import PresignedPost, get_object_store
from app.models import (
    BusinessHours,
    DatasetUpload,
    Department,
    DepartmentAlias,
    HistoricalTicket,
    OnboardingState,
    SlaPolicy,
)
from app.services import audit, ingest
from app.services import departments as department_service
from app.services.audit import Actor
from app.services.ingest import normalise_department

logger = logging.getLogger("apuris.onboarding")

STEPS = ("upload", "map", "validate", "departments", "sla")
DONE = "done"
DATA_STEPS = ("upload", "map", "validate")  # skipped by the starter-template path

DEFAULT_SLA: dict[str, tuple[int, int]] = {  # minutes: (first response, resolution)
    "P1": (60, 8 * 60),
    "P2": (4 * 60, 24 * 60),
    "P3": (8 * 60, 72 * 60),
    "P4": (24 * 60, 120 * 60),
}
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_SCHEDULE: dict[str, list[dict[str, str]]] = {
    day: ([{"start": "09:00", "end": "18:00"}] if day in WEEKDAYS[:5] else []) for day in WEEKDAYS
}
DEFAULT_TIMEZONE = "Asia/Kolkata"
CONTENT_TYPES = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "seed" / "templates"


# --- Tenant set-up ------------------------------------------------------------------------


async def initialise_tenant(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Called at sign-up: wizard state, default SLA targets and business hours."""
    db.add(OnboardingState(tenant_id=tenant_id, current_step="upload", completed_steps=[]))
    for priority, (first, resolution) in DEFAULT_SLA.items():
        db.add(
            SlaPolicy(
                tenant_id=tenant_id,
                priority=priority,
                first_response_mins=first,
                resolution_mins=resolution,
                business_hours_only=True,
            )
        )
    db.add(
        BusinessHours(
            tenant_id=tenant_id,
            timezone=DEFAULT_TIMEZONE,
            weekly_schedule=DEFAULT_SCHEDULE,
            holidays=[],
        )
    )
    await db.flush()


# --- Wizard state -------------------------------------------------------------------------


async def get_state(db: AsyncSession, tenant_id: uuid.UUID) -> OnboardingState:
    state = await db.get(OnboardingState, tenant_id)
    if state is None:  # tenants created before M3
        await initialise_tenant(db, tenant_id)
        state = await db.get(OnboardingState, tenant_id)
        if state is None:
            raise RuntimeError("onboarding_state was not created")
    return state


async def summary(db: AsyncSession) -> dict[str, int]:
    tickets = (await db.execute(select(func.count()).select_from(HistoricalTicket))).scalar_one()
    departments = (
        await db.execute(
            select(func.count()).select_from(Department).where(Department.is_active.is_(True))
        )
    ).scalar_one()
    policies = (await db.execute(select(func.count()).select_from(SlaPolicy))).scalar_one()
    return {
        "tickets_imported": int(tickets),
        "departments": int(departments),
        "sla_policies": int(policies),
    }


async def _check_step_complete(db: AsyncSession, state: OnboardingState, step: str) -> None:
    def blocked(message: str) -> AppError:
        return AppError(message, code="step_incomplete", details={"step": step})

    upload = await db.get(DatasetUpload, state.active_upload_id) if state.active_upload_id else None
    if step in DATA_STEPS and state.used_starter_template:
        return
    if step == "upload" and (upload is None or upload.profile is None):
        raise blocked("Upload a file and wait for it to be read, or pick a starter template.")
    if step == "map" and (upload is None or not upload.column_mapping):
        raise blocked("Save a column mapping first.")
    if step == "map" and upload is not None and upload.profile is not None:
        headers = [c["name"] for c in upload.profile["columns"]]
        problems = ingest.validate_mapping(headers, upload.column_mapping or {})
        if problems:
            raise blocked(" ".join(problems))
    if step == "validate" and (upload is None or upload.status != "ready"):
        raise blocked("Run the import and wait for it to finish.")
    if step == "departments":
        active = list(
            (await db.execute(select(Department).where(Department.is_active.is_(True)))).scalars()
        )
        if not active:
            raise blocked("Add at least one department.")
        missing = [d.name for d in active if not d.description.strip()]
        if missing:
            raise AppError(
                "Write a one-line description for every department.",
                code="step_incomplete",
                details={"step": step, "departments": missing},
            )
    if step == "sla":
        count = (await db.execute(select(func.count()).select_from(SlaPolicy))).scalar_one()
        if count < len(DEFAULT_SLA):
            raise blocked("Save SLA targets for P1 to P4.")


async def update_state(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    current_step: str | None,
    complete_step: str | None,
    actor: Actor,
) -> OnboardingState:
    state = await get_state(db, tenant_id)
    completed = list(state.completed_steps)
    if complete_step is not None:
        await _check_step_complete(db, state, complete_step)
        if complete_step not in completed:
            completed.append(complete_step)
        position = STEPS.index(complete_step)
        next_step = next((s for s in STEPS[position + 1 :] if s not in completed), None)
        if next_step is None:
            next_step = next((s for s in STEPS if s not in completed), DONE)
        state.current_step = next_step
    if current_step is not None:
        if current_step == DONE:
            if any(s not in completed for s in STEPS):
                raise AppError("Finish every step first.", code="step_incomplete")
        else:
            reachable = {s for s in STEPS if s in completed}
            reachable.add(next((s for s in STEPS if s not in completed), STEPS[-1]))
            if current_step not in reachable:
                raise AppError(
                    "Finish the earlier steps first.",
                    code="step_locked",
                    details={"step": current_step},
                )
        state.current_step = current_step
    ordered = [s for s in STEPS if s in completed]
    if ordered != state.completed_steps:
        state.completed_steps = ordered
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.state_changed",
        entity="onboarding_state",
        entity_id=tenant_id,
        diff={"current_step": state.current_step, "completed_steps": ordered},
    )
    await db.flush()
    return state


# --- Uploads ------------------------------------------------------------------------------


def _upload_prefix(tenant_id: uuid.UUID) -> str:
    return f"tenants/{tenant_id}/uploads/"


def _safe_name(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "upload"
    return cleaned[-120:]


def _file_type(name: str) -> ingest.FileType:
    try:
        return ingest.file_type_for(name)
    except ingest.IngestError as exc:
        raise AppError(str(exc), code="unsupported_file") from exc


def presign(tenant_id: uuid.UUID, filename: str, size_bytes: int) -> tuple[str, PresignedPost, int]:
    settings = get_settings()
    file_type = _file_type(filename)
    if size_bytes > settings.upload_max_bytes:
        raise AppError(
            f"Files can be up to {settings.upload_max_bytes // (1024 * 1024)} MB.",
            code="file_too_large",
        )
    key = f"{_upload_prefix(tenant_id)}{uuid.uuid4().hex}/{_safe_name(filename)}"
    expires = 15 * 60
    post = get_object_store().presign_post(
        key, CONTENT_TYPES[file_type], settings.upload_max_bytes, expires
    )
    return key, post, expires


async def register_upload(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    file_key: str,
    original_name: str,
    actor: Actor,
) -> DatasetUpload:
    settings = get_settings()
    if not file_key.startswith(_upload_prefix(tenant_id)) or ".." in file_key:
        raise AppError("That file doesn't belong to this workspace.", code="invalid_file_key")
    _file_type(original_name)
    size = get_object_store().size(file_key)
    if size is None:
        raise AppError("We can't find the uploaded file. Upload it again.", code="upload_missing")
    if size > settings.upload_max_bytes:
        get_object_store().delete(file_key)
        raise AppError("The file is too large.", code="file_too_large")
    existing = (
        await db.execute(select(DatasetUpload).where(DatasetUpload.file_key == file_key))
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    upload = DatasetUpload(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        file_key=file_key,
        original_name=Path(original_name).name[:255],
        size_bytes=size,
        status="uploaded",
        uploaded_by=actor.id,
    )
    db.add(upload)
    await db.flush()
    state = await get_state(db, tenant_id)
    state.active_upload_id = upload.id
    # A new file restarts the data steps.
    state.completed_steps = [s for s in state.completed_steps if s not in DATA_STEPS]
    state.used_starter_template = False
    state.current_step = "upload"
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.upload_registered",
        entity="dataset_upload",
        entity_id=upload.id,
        diff={"name": upload.original_name, "size_bytes": size},
    )
    await db.flush()
    return upload


async def get_upload(db: AsyncSession, upload_id: uuid.UUID) -> DatasetUpload:
    upload = await db.get(DatasetUpload, upload_id)
    if upload is None:
        raise NotFoundError("Upload not found.")
    return upload


async def list_uploads(db: AsyncSession) -> list[DatasetUpload]:
    return list(
        (
            await db.execute(select(DatasetUpload).order_by(DatasetUpload.created_at.desc()))
        ).scalars()
    )


async def save_mapping(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    upload_id: uuid.UUID,
    mapping: dict[str, str],
    actor: Actor,
) -> DatasetUpload:
    upload = await get_upload(db, upload_id)
    if upload.profile is None or upload.status in ("uploaded", "validating"):
        raise AppError("Wait for the file to be read first.", code="upload_not_ready")
    headers = [c["name"] for c in upload.profile["columns"]]
    full = {h: mapping.get(h, "ignore") for h in headers} | mapping
    problems = ingest.validate_mapping(headers, full)
    if problems:
        raise AppError(" ".join(problems), code="invalid_mapping", details={"problems": problems})
    upload.column_mapping = full
    if upload.status == "ready":
        upload.status = "needs_mapping"  # the old import no longer matches the mapping
    state = await get_state(db, tenant_id)
    state.completed_steps = [s for s in state.completed_steps if s != "validate"]
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.mapping_saved",
        entity="dataset_upload",
        entity_id=upload.id,
        diff={"mapping": full},
    )
    await db.flush()
    return upload


async def mark_failed(db: AsyncSession, upload_id: uuid.UUID, message: str) -> None:
    upload = await get_upload(db, upload_id)
    upload.status = "failed"
    upload.validation_report = {**(upload.validation_report or {}), "error": message}
    await db.flush()


async def start_import(
    db: AsyncSession, tenant_id: uuid.UUID, upload_id: uuid.UUID, actor: Actor
) -> DatasetUpload:
    upload = await get_upload(db, upload_id)
    if upload.status == "validating":
        started = upload.updated_at
        if datetime.now(UTC) - started < timedelta(seconds=JOB_TIMEOUT_SECONDS + 60):
            raise AppError("This file is already being imported.", code="import_running")
        # Longer than any job may run: the worker died or the job was lost. Start over.
        logger.warning("import_restarted_after_timeout", extra={"upload_id": str(upload.id)})
    if upload.profile is None or not upload.column_mapping:
        raise AppError("Save a column mapping first.", code="mapping_required")
    upload.status = "validating"
    report = dict(upload.validation_report or {})
    report.pop("error", None)
    upload.validation_report = report or None
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.import_started",
        entity="dataset_upload",
        entity_id=upload.id,
    )
    await db.flush()
    return upload


# --- SLA and business hours ---------------------------------------------------------------


async def list_sla(db: AsyncSession) -> list[SlaPolicy]:
    return list((await db.execute(select(SlaPolicy).order_by(SlaPolicy.priority))).scalars())


async def replace_sla(
    db: AsyncSession, tenant_id: uuid.UUID, policies: list[dict[str, Any]], actor: Actor
) -> list[SlaPolicy]:
    existing = {p.priority: p for p in await list_sla(db)}
    diff: dict[str, Any] = {}
    for item in policies:
        policy = existing.get(item["priority"])
        if policy is None:
            policy = SlaPolicy(tenant_id=tenant_id, **item)
            db.add(policy)
            diff[item["priority"]] = item
            continue
        changed = {k: v for k, v in item.items() if getattr(policy, k) != v}
        for key, value in changed.items():
            setattr(policy, key, value)
        if changed:
            diff[item["priority"]] = changed
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.sla_updated",
        entity="sla_policy",
        diff=diff,
    )
    await db.flush()
    return await list_sla(db)


async def get_business_hours(
    db: AsyncSession, tenant_id: uuid.UUID, department_id: uuid.UUID | None = None
) -> BusinessHours:
    hours = (
        await db.execute(
            select(BusinessHours).where(
                BusinessHours.tenant_id == tenant_id,
                (
                    BusinessHours.department_id == department_id
                    if department_id is not None
                    else BusinessHours.department_id.is_(None)
                ),
            )
        )
    ).scalar_one_or_none()
    if hours is None:
        inherited = await get_business_hours(db, tenant_id) if department_id else None
        hours = BusinessHours(
            tenant_id=tenant_id,
            department_id=department_id,
            timezone=inherited.timezone if inherited else DEFAULT_TIMEZONE,
            weekly_schedule=inherited.weekly_schedule if inherited else DEFAULT_SCHEDULE,
            holidays=inherited.holidays if inherited else [],
            risk_thresholds=(
                inherited.risk_thresholds if inherited else {"medium": 0.4, "high": 0.7}
            ),
        )
        db.add(hours)
        await db.flush()
    return hours


async def replace_business_hours(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    data: dict[str, Any],
    actor: Actor,
    department_id: uuid.UUID | None = None,
) -> BusinessHours:
    hours = await get_business_hours(db, tenant_id, department_id)
    hours.timezone = data["timezone"]
    hours.weekly_schedule = data["weekly_schedule"]
    hours.holidays = data["holidays"]
    hours.risk_thresholds = data.get("risk_thresholds", hours.risk_thresholds)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.business_hours_updated",
        entity="business_hours",
        entity_id=hours.id,
        diff={"timezone": data["timezone"]},
    )
    await db.flush()
    return hours


# --- Starter templates --------------------------------------------------------------------


@lru_cache
def load_templates() -> dict[str, dict[str, Any]]:
    templates = {}
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        data = json.loads(path.read_text())
        templates[data["key"]] = data
    return templates


async def apply_template(
    db: AsyncSession, tenant_id: uuid.UUID, key: str, actor: Actor
) -> tuple[OnboardingState, int]:
    template = load_templates().get(key)
    if template is None:
        raise NotFoundError("Starter template not found.")
    by_name = {d.name.casefold(): d for d in (await db.execute(select(Department))).scalars()}
    aliased = set((await db.execute(select(DepartmentAlias.raw_value))).scalars())
    created = 0
    reactivated = 0
    for item in template["departments"]:
        department = by_name.get(item["name"].casefold())
        if department is not None and not department.is_active:
            # Choosing a template that lists this department means the tenant wants it
            # back; leaving it inactive would leave the departments step uncompletable.
            department.is_active = True
            reactivated += 1
        if department is None:
            department = Department(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                name=item["name"],
                description=item["description"],
                email_alias=item.get("email_alias"),
            )
            db.add(department)
            by_name[item["name"].casefold()] = department
            created += 1
        elif not department.description:
            department.description = item["description"]
        await db.flush()
        for raw in [item["name"], *item.get("aliases", [])]:
            norm = normalise_department(raw)
            if norm not in aliased:
                db.add(
                    DepartmentAlias(
                        tenant_id=tenant_id, raw_value=norm, department_id=department.id
                    )
                )
                aliased.add(norm)
    await db.flush()
    # Tickets already imported may match the template's names and aliases.
    await department_service.backfill(db, tenant_id)
    state = await get_state(db, tenant_id)
    state.used_starter_template = True
    state.starter_template_key = key
    completed = set(state.completed_steps) | set(DATA_STEPS)
    state.completed_steps = [s for s in STEPS if s in completed]
    state.current_step = next((s for s in STEPS if s not in completed), DONE)
    audit.record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="onboarding.template_applied",
        entity="onboarding_state",
        entity_id=tenant_id,
        diff={
            "template": key,
            "departments_created": created,
            "departments_reactivated": reactivated,
        },
    )
    await db.flush()
    return state, created
