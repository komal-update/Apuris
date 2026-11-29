"""Admin-only model routing settings and retraining controls."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from app.api.deps import DB, Staff, require_permission
from app.core.errors import AppError
from app.core.jobs import JobQueueUnavailable, enqueue
from app.jobs.routing import train_routing
from app.models import JobRun, MLModel, MLRoutingConfig, ModelVersion
from app.schemas.issue_tree import JobOut
from app.schemas.routing import (
    RoutingJobOut,
    RoutingModelOut,
    RoutingSettingsOut,
    RoutingSettingsUpdate,
)

router = APIRouter(prefix="/routing", tags=["routing"])
Admin = Annotated[Staff, Depends(require_permission("onboarding:write"))]


async def _model(db: DB, tenant_id: uuid.UUID, task: str, fallback: str) -> RoutingModelOut:
    model = (
        await db.execute(
            select(MLModel).where(MLModel.tenant_id == tenant_id, MLModel.task == task)
        )
    ).scalar_one_or_none()
    if model is None:
        return RoutingModelOut(task=task, strategy=fallback)
    version = (
        await db.execute(
            select(ModelVersion).where(
                ModelVersion.model_id == model.id,
                ModelVersion.is_live.is_(True),
            )
        )
    ).scalar_one_or_none()
    return RoutingModelOut(
        task=task,
        strategy=model.strategy,
        version=version.version if version else None,
        model_version_id=version.id if version else None,
        metrics=version.metrics if version else {},
        trained_at=version.trained_at if version else None,
    )


async def _settings(db: DB, staff: Staff) -> RoutingSettingsOut:
    config = (
        await db.execute(
            select(MLRoutingConfig).where(MLRoutingConfig.tenant_id == staff.tenant.id)
        )
    ).scalar_one_or_none()
    job = (
        await db.execute(
            select(JobRun)
            .where(JobRun.tenant_id == staff.tenant.id, JobRun.kind == "routing_train")
            .order_by(JobRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return RoutingSettingsOut(
        classifier_enabled=config.classifier_enabled if config else True,
        confidence_threshold=config.confidence_threshold if config else 0.60,
        department=await _model(db, staff.tenant.id, "department", "ZeroShot"),
        priority=await _model(db, staff.tenant.id, "priority", "IssueDefault"),
        latest_job=JobOut.model_validate(job) if job else None,
    )


@router.get("/settings", response_model=RoutingSettingsOut)
async def get_routing_settings(db: DB, staff: Admin) -> RoutingSettingsOut:
    return await _settings(db, staff)


@router.patch("/settings", response_model=RoutingSettingsOut)
async def update_routing_settings(
    body: RoutingSettingsUpdate, db: DB, staff: Admin
) -> RoutingSettingsOut:
    values = body.model_dump(exclude_unset=True)
    if not values:
        raise AppError("Choose a routing setting to change.", code="empty_update")
    config = (
        await db.execute(
            select(MLRoutingConfig).where(MLRoutingConfig.tenant_id == staff.tenant.id)
        )
    ).scalar_one_or_none()
    if config is None:
        config = MLRoutingConfig(tenant_id=staff.tenant.id)
        db.add(config)
    for key, value in values.items():
        setattr(config, key, value)
    await db.commit()
    return await _settings(db, staff)


@router.post("/retrain", response_model=RoutingJobOut, status_code=status.HTTP_202_ACCEPTED)
async def retrain_routing(db: DB, staff: Admin) -> RoutingJobOut:
    job = (
        await db.execute(
            select(JobRun).where(
                JobRun.tenant_id == staff.tenant.id,
                JobRun.kind == "routing_train",
                JobRun.status.in_(("queued", "running")),
            )
        )
    ).scalar_one_or_none()
    created = job is None
    if job is None:
        job = JobRun(
            tenant_id=staff.tenant.id,
            kind="routing_train",
            status="queued",
            stage="queued",
            progress=0,
            created_by=staff.user.id,
        )
        db.add(job)
        await db.flush()
    job_id = job.id
    await db.commit()
    if created:
        try:
            await enqueue(train_routing, str(job_id), str(staff.tenant.id))
        except JobQueueUnavailable:
            job.status = "failed"
            job.stage = "failed"
            job.error = "Background routing training is unavailable."
            await db.commit()
            raise
    db.expire_all()
    job = await db.get(JobRun, job_id)
    return RoutingJobOut(job=JobOut.model_validate(job), created=created)
