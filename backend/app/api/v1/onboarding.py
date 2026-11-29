"""Company onboarding: wizard state, uploads, departments, SLA targets, business hours and
starter templates. Owners and admins (`onboarding:write`) can change things; agents and
viewers (`onboarding:read`) can look."""

import asyncio
import uuid
from collections.abc import Callable, Iterator
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.api.deps import DB, Staff, require_permission
from app.core.errors import NotFoundError
from app.core.jobs import JobQueueUnavailable, enqueue
from app.core.storage import get_object_store
from app.jobs.onboarding import import_upload, profile_upload, rejected_key
from app.models import BusinessHours, DatasetUpload, OnboardingState
from app.schemas.onboarding import (
    ApplyTemplateResponse,
    BusinessHoursIn,
    BusinessHoursOut,
    DepartmentCreate,
    DepartmentList,
    DepartmentOut,
    DepartmentUpdate,
    MappingRequest,
    MergeRequest,
    OnboardingStateOut,
    OnboardingStatePatch,
    OnboardingSummary,
    PrefillRequest,
    PrefillResponse,
    PresignRequest,
    PresignResponse,
    RegisterUploadRequest,
    SlaPolicyList,
    SlaPolicyOut,
    SlaPolicyReplace,
    StarterTemplate,
    StarterTemplateList,
    Step,
    TimeRange,
    UploadDetail,
    UploadList,
    UploadOut,
    Weekday,
)
from app.services import departments, onboarding

router = APIRouter(tags=["onboarding"])

Read = Annotated[Staff, Depends(require_permission("onboarding:read"))]
Write = Annotated[Staff, Depends(require_permission("onboarding:write"))]


async def _state_out(db: DB, state: OnboardingState) -> OnboardingStateOut:
    return OnboardingStateOut(
        current_step=cast(Step | Literal["done"], state.current_step),
        completed_steps=cast(list[Step], state.completed_steps),
        used_starter_template=state.used_starter_template,
        starter_template_key=state.starter_template_key,
        active_upload_id=state.active_upload_id,
        summary=OnboardingSummary(**await onboarding.summary(db)),
    )


async def _departments_out(db: DB) -> list[DepartmentOut]:
    return [
        DepartmentOut(
            id=d.id,
            name=d.name,
            description=d.description,
            email_alias=d.email_alias,
            is_active=d.is_active,
            round_robin_enabled=d.round_robin_enabled,
            aliases=aliases,
            ticket_count=count,
        )
        for d, aliases, count in await departments.list_departments(db)
    ]


def _hours_out(hours: BusinessHours) -> BusinessHoursOut:
    return BusinessHoursOut(
        id=hours.id,
        timezone=hours.timezone,
        weekly_schedule=cast(dict[Weekday, list[TimeRange]], hours.weekly_schedule),
        holidays=hours.holidays,
        risk_thresholds=hours.risk_thresholds,
    )


async def _enqueue_or_fail(
    db: DB, upload_id: uuid.UUID, job: Callable[[str, str], None], tenant_id: uuid.UUID
) -> None:
    """Queue a job for an upload. If that fails, mark the upload failed rather than leave
    it "in progress" with nothing running, then report 503."""
    try:
        await enqueue(job, str(upload_id), str(tenant_id))
    except JobQueueUnavailable as exc:
        await onboarding.mark_failed(db, upload_id, exc.message)
        await db.commit()
        raise


# --- State ----------------------------------------------------------------------------------


@router.get("/onboarding/state", response_model=OnboardingStateOut, summary="Wizard progress")
async def get_onboarding_state(db: DB, staff: Read) -> OnboardingStateOut:
    state = await onboarding.get_state(db, staff.tenant.id)
    out = await _state_out(db, state)
    await db.commit()
    return out


@router.patch(
    "/onboarding/state",
    response_model=OnboardingStateOut,
    summary="Complete a step or move between reached steps",
)
async def update_onboarding_state(
    body: OnboardingStatePatch, db: DB, staff: Write
) -> OnboardingStateOut:
    state = await onboarding.update_state(
        db,
        staff.tenant.id,
        current_step=body.current_step,
        complete_step=body.complete_step,
        actor=staff.actor,
    )
    out = await _state_out(db, state)
    await db.commit()
    return out


# --- Uploads --------------------------------------------------------------------------------


@router.post(
    "/onboarding/uploads/presign",
    response_model=PresignResponse,
    summary="Get a presigned POST for uploading a CSV or XLSX (up to 100 MB) to storage",
)
async def presign_upload(body: PresignRequest, staff: Write) -> PresignResponse:
    key, post, expires = await asyncio.to_thread(
        onboarding.presign, staff.tenant.id, body.filename, body.size_bytes
    )
    return PresignResponse(file_key=key, url=post.url, fields=post.fields, expires_in=expires)


@router.post(
    "/onboarding/uploads",
    response_model=UploadOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register an uploaded file and start reading it",
)
async def register_upload(body: RegisterUploadRequest, db: DB, staff: Write) -> UploadOut:
    upload = await onboarding.register_upload(
        db, staff.tenant.id, body.file_key, body.original_name, staff.actor
    )
    queue = upload.status == "uploaded"
    out = UploadOut.model_validate(upload)
    await db.commit()
    if queue:
        await _enqueue_or_fail(db, upload.id, profile_upload, staff.tenant.id)
    return out


@router.get("/onboarding/uploads", response_model=UploadList, summary="Uploads, newest first")
async def list_uploads(db: DB, _: Read) -> UploadList:
    return UploadList(
        items=[UploadOut.model_validate(u) for u in await onboarding.list_uploads(db)]
    )


@router.get(
    "/onboarding/uploads/{upload_id}",
    response_model=UploadDetail,
    summary="One upload with its status, profile, mapping and validation report",
)
async def get_upload(upload_id: uuid.UUID, db: DB, _: Read) -> UploadDetail:
    return UploadDetail.model_validate(await onboarding.get_upload(db, upload_id))


@router.post(
    "/onboarding/uploads/{upload_id}/mapping",
    response_model=UploadDetail,
    summary="Save the column mapping",
)
async def save_upload_mapping(
    upload_id: uuid.UUID, body: MappingRequest, db: DB, staff: Write
) -> UploadDetail:
    upload = await onboarding.save_mapping(
        db, staff.tenant.id, upload_id, dict(body.mapping), staff.actor
    )
    out = UploadDetail.model_validate(upload)
    await db.commit()
    return out


@router.post(
    "/onboarding/uploads/{upload_id}/import",
    response_model=UploadOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Validate and import (or re-import) the upload's tickets",
)
async def start_upload_import(upload_id: uuid.UUID, db: DB, staff: Write) -> UploadOut:
    upload = await onboarding.start_import(db, staff.tenant.id, upload_id, staff.actor)
    out = UploadOut.model_validate(upload)
    await db.commit()
    await _enqueue_or_fail(db, upload.id, import_upload, staff.tenant.id)
    return out


RejectReason = Literal["empty_text", "unparseable_date", "duplicate"]


@router.get(
    "/onboarding/uploads/{upload_id}/rejected.csv",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/csv": {}}, "description": "Rejected rows"}},
    summary="Download rejected rows as CSV, optionally for one reason",
)
async def download_rejected_rows(
    upload_id: uuid.UUID,
    db: DB,
    _: Read,
    reason: RejectReason | None = Query(default=None),
) -> StreamingResponse:
    upload: DatasetUpload = await onboarding.get_upload(db, upload_id)
    report = upload.validation_report or {}
    if upload.status != "ready" or not report.get("rows_rejected"):
        raise NotFoundError("This upload has no rejected rows.")
    store = get_object_store()
    key = rejected_key(upload)
    try:
        chunks = store.open(key)
        first = next(chunks, b"")
    except KeyError as exc:
        raise NotFoundError("This upload has no rejected rows.") from exc

    def lines() -> Iterator[bytes]:
        if reason is None:
            yield first
            yield from chunks
            return
        # Filter by the reason column (the second one), keeping the header.
        import csv
        import io

        raw = b"".join([first, *chunks]).decode("utf-8")
        reader = csv.reader(io.StringIO(raw, newline=""))
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(next(reader))
        for row in reader:
            if len(row) > 1 and row[1] == reason:
                writer.writerow(row)
        yield out.getvalue().encode()

    filename = f"rejected-{reason or 'all'}-{upload.id.hex[:8]}.csv"
    return StreamingResponse(
        lines(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --- Departments ----------------------------------------------------------------------------


@router.get("/departments", response_model=DepartmentList, summary="Departments")
async def list_departments(db: DB, _: Read) -> DepartmentList:
    return DepartmentList(items=await _departments_out(db))


@router.post(
    "/departments",
    response_model=DepartmentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a department",
)
async def create_department(body: DepartmentCreate, db: DB, staff: Write) -> DepartmentOut:
    department = await departments.create(db, staff.tenant.id, body.model_dump(), staff.actor)
    await db.commit()
    return next(d for d in await _departments_out(db) if d.id == department.id)


@router.patch(
    "/departments/{department_id}",
    response_model=DepartmentOut,
    summary="Rename or edit a department, or change which raw values map to it",
)
async def update_department(
    department_id: uuid.UUID, body: DepartmentUpdate, db: DB, staff: Write
) -> DepartmentOut:
    await departments.update_department(
        db,
        staff.tenant.id,
        department_id,
        body.model_dump(exclude_unset=True),
        staff.actor,
    )
    await db.commit()
    return next(d for d in await _departments_out(db) if d.id == department_id)


@router.delete(
    "/departments/{department_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a department; its tickets become unassigned",
)
async def delete_department(department_id: uuid.UUID, db: DB, staff: Write) -> Response:
    await departments.delete_department(db, staff.tenant.id, department_id, staff.actor)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/departments/merge",
    response_model=DepartmentOut,
    summary="Merge one department into another",
)
async def merge_departments(body: MergeRequest, db: DB, staff: Write) -> DepartmentOut:
    target = await departments.merge(
        db, staff.tenant.id, body.source_id, body.target_id, staff.actor
    )
    await db.commit()
    return next(d for d in await _departments_out(db) if d.id == target.id)


@router.post(
    "/departments/prefill",
    response_model=PrefillResponse,
    summary="Create departments from the distinct values found in an import",
)
async def prefill_departments(body: PrefillRequest, db: DB, staff: Write) -> PrefillResponse:
    created = await departments.prefill_from_upload(
        db, staff.tenant.id, body.upload_id, staff.actor
    )
    await db.commit()
    return PrefillResponse(created=created, items=await _departments_out(db))


# --- SLA policies and business hours --------------------------------------------------------


@router.get("/sla-policies", response_model=SlaPolicyList, summary="SLA targets for P1-P4")
async def list_sla_policies(db: DB, _: Read) -> SlaPolicyList:
    return SlaPolicyList(
        items=[SlaPolicyOut.model_validate(p) for p in await onboarding.list_sla(db)]
    )


@router.put("/sla-policies", response_model=SlaPolicyList, summary="Replace all SLA targets")
async def replace_sla_policies(body: SlaPolicyReplace, db: DB, staff: Write) -> SlaPolicyList:
    policies = await onboarding.replace_sla(
        db, staff.tenant.id, [p.model_dump() for p in body.items], staff.actor
    )
    out = SlaPolicyList(items=[SlaPolicyOut.model_validate(p) for p in policies])
    await db.commit()
    return out


@router.get("/business-hours", response_model=BusinessHoursOut, summary="Business hours")
async def get_business_hours(
    db: DB, staff: Read, department_id: uuid.UUID | None = None
) -> BusinessHoursOut:
    hours = await onboarding.get_business_hours(db, staff.tenant.id, department_id)
    out = _hours_out(hours)
    await db.commit()
    return out


@router.put("/business-hours", response_model=BusinessHoursOut, summary="Replace business hours")
async def replace_business_hours(
    body: BusinessHoursIn,
    db: DB,
    staff: Write,
    department_id: uuid.UUID | None = None,
) -> BusinessHoursOut:
    hours = await onboarding.replace_business_hours(
        db, staff.tenant.id, body.model_dump(mode="json"), staff.actor, department_id
    )
    out = _hours_out(hours)
    await db.commit()
    return out


# --- Starter templates ----------------------------------------------------------------------


@router.get(
    "/starter-templates",
    response_model=StarterTemplateList,
    summary="Industry starter templates",
)
async def list_starter_templates(_: Read) -> StarterTemplateList:
    return StarterTemplateList(
        items=[StarterTemplate.model_validate(t) for t in onboarding.load_templates().values()]
    )


@router.post(
    "/starter-templates/{key}/apply",
    response_model=ApplyTemplateResponse,
    summary="Skip the upload: create a template's departments and jump to that step",
)
async def apply_starter_template(key: str, db: DB, staff: Write) -> ApplyTemplateResponse:
    state, created = await onboarding.apply_template(db, staff.tenant.id, key, staff.actor)
    out = ApplyTemplateResponse(departments_created=created, state=await _state_out(db, state))
    await db.commit()
    return out
