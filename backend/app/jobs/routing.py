"""Background M9 training job. Serialized estimators are stored only in MinIO."""

import io
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from typing import Any

import joblib  # type: ignore[import-untyped]
from apuris_ml.embed import get_embedder
from apuris_ml.routing.training import RoutingExample, train_best
from apuris_ml.routing.zeroshot import DepartmentProfile
from apuris_ml.text import redact
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_sync_sessionmaker
from app.core.storage import get_object_store
from app.core.tenancy import bind_tenant_sync
from app.models import (
    ChatMessage,
    Department,
    HistoricalTicket,
    IssueNode,
    IssueTreeVersion,
    JobRun,
    MLModel,
    MLRoutingConfig,
    ModelVersion,
    Ticket,
)

logger = logging.getLogger("apuris.jobs.routing")


@contextmanager
def _session(tenant_id: uuid.UUID) -> Iterator[Session]:
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, tenant_id)
        yield db


def _set_job(job_id: uuid.UUID, tenant_id: uuid.UUID, **values: Any) -> None:
    with _session(tenant_id) as db:
        db.execute(update(JobRun).where(JobRun.id == job_id).values(**values))
        db.commit()


def _training_data(db: Session) -> tuple[list[RoutingExample], list[RoutingExample]]:
    historical = list(
        db.execute(
            select(
                HistoricalTicket.id,
                HistoricalTicket.subject,
                HistoricalTicket.body,
                HistoricalTicket.department_id,
                HistoricalTicket.priority,
                HistoricalTicket.opened_at,
            ).where(HistoricalTicket.department_id.is_not(None))
        ).all()
    )
    department_rows = [
        RoutingExample(
            redact(f"{row.subject or ''}\n{row.body}"),
            str(row.department_id),
            row.opened_at,
            row.priority,
            str(row.id),
        )
        for row in historical
    ]
    closed = list(
        db.execute(
            select(Ticket).where(
                Ticket.status == "closed",
                Ticket.routed_by == "human",
                Ticket.department_id.is_not(None),
            )
        ).scalars()
    )
    chat_ids = []
    for ticket in closed:
        raw_id = ticket.source_payload.get("chat_session_id")
        if raw_id:
            with suppress(ValueError):
                chat_ids.append(uuid.UUID(str(raw_id)))
    chat_text: dict[uuid.UUID, str] = {}
    if chat_ids:
        messages = db.execute(
            select(ChatMessage.session_id, ChatMessage.content_redacted)
            .where(ChatMessage.session_id.in_(chat_ids), ChatMessage.sender == "customer")
            .order_by(ChatMessage.session_id, ChatMessage.sequence)
        ).all()
        for session_id, content in messages:
            chat_text[session_id] = (chat_text.get(session_id, "") + " " + content)[:500]
    for ticket in closed:
        path = ticket.source_payload.get("issue_path") or ticket.source_payload.get("path") or []
        summary = ticket.source_payload.get("user_summary") or ticket.description
        raw_id = ticket.source_payload.get("chat_session_id")
        transcript = ""
        if raw_id:
            with suppress(ValueError):
                transcript = chat_text.get(uuid.UUID(str(raw_id)), "")
        text = "\n".join([" > ".join(path), summary, transcript[:500]])
        department_rows.append(
            RoutingExample(
                redact(text),
                str(ticket.department_id),
                ticket.closed_at or ticket.updated_at,
                ticket.priority,
                str(ticket.id),
            )
        )
    priority_rows = [row for row in department_rows if row.priority in ("P1", "P2", "P3", "P4")]
    priority_rows = [
        RoutingExample(row.text, row.priority or "P3", row.at, row.priority, row.example_id)
        for row in priority_rows
    ]
    return department_rows, priority_rows


def _store_model(
    db: Session,
    tenant_id: uuid.UUID,
    task: str,
    classifier: Any,
    strategy: str,
    metrics: dict[str, Any],
    snapshot: dict[str, Any],
) -> str | None:
    model = db.execute(
        select(MLModel).where(MLModel.tenant_id == tenant_id, MLModel.task == task)
    ).scalar_one_or_none()
    if model is None:
        model = MLModel(tenant_id=tenant_id, task=task, strategy=strategy)
        db.add(model)
        db.flush()
    model.strategy = strategy
    previous = list(
        db.execute(select(ModelVersion).where(ModelVersion.model_id == model.id)).scalars()
    )
    for version in previous:
        version.is_live = False
    version_name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    artifact_key: str | None = None
    if classifier is not None:
        artifact_key = (
            f"ml-artifacts/tenants/{tenant_id}/{task}/"
            f"{version_name}-{uuid.uuid4().hex[:8]}.joblib"
        )
        artifact = io.BytesIO()
        joblib.dump(classifier, artifact, compress=3)
        get_object_store().upload(
            artifact_key, io.BytesIO(artifact.getvalue()), "application/octet-stream"
        )
    row = ModelVersion(
        model_id=model.id,
        tenant_id=tenant_id,
        version=version_name,
        artifact_uri=artifact_key,
        metrics=metrics,
        data_snapshot=snapshot,
        is_live=True,
        trained_at=datetime.now(UTC),
    )
    db.add(row)
    db.flush()
    return str(row.id)


def train_routing(job_id_raw: str, tenant_id_raw: str) -> None:
    job_id, tenant_id = uuid.UUID(job_id_raw), uuid.UUID(tenant_id_raw)
    _set_job(
        job_id,
        tenant_id,
        status="running",
        stage="loading_data",
        progress=5,
        started_at=datetime.now(UTC),
    )
    started = datetime.now(UTC)
    try:
        with _session(tenant_id) as db:
            job = db.get(JobRun, job_id)
            if job is None or job.kind != "routing_train":
                return
            departments = list(db.execute(select(Department)).scalars())
            department_names = {str(item.id): item.name for item in departments}
            published = db.execute(
                select(IssueTreeVersion.id).where(IssueTreeVersion.status == "published")
            ).scalar_one_or_none()
            titles: dict[uuid.UUID, list[str]] = {}
            if published:
                for department_id, title in db.execute(
                    select(IssueNode.default_department_id, IssueNode.title).where(
                        IssueNode.version_id == published,
                        IssueNode.default_department_id.is_not(None),
                    )
                ).all():
                    titles.setdefault(department_id, []).append(title)
            profiles = [
                DepartmentProfile(
                    str(item.id),
                    " ".join([item.name, item.description or "", *titles.get(item.id, [])]),
                )
                for item in departments
                if item.is_active and item.name != "Triage"
            ]
            department_rows, priority_rows = _training_data(db)
            snapshot = {
                "historical_and_confirmed_ticket_count": len(department_rows),
                "priority_labelled_count": len(priority_rows),
                "department_ids": sorted({row.label for row in department_rows}),
                "department_names": department_names,
                "trained_at": started.isoformat(),
            }
        _set_job(job_id, tenant_id, stage="training_department", progress=20)
        embedder = get_embedder(get_settings().embedding_model)
        department_model, department_metrics = train_best(department_rows, embedder, profiles)
        department_strategy = department_model.strategy if department_model else "ZeroShot"
        _set_job(job_id, tenant_id, stage="training_priority", progress=65)
        priority_model, priority_metrics = train_best(
            priority_rows, embedder, zero_shot_floor=False
        )
        priority_strategy = (
            priority_model.strategy
            if priority_model
            else str(priority_metrics.get("strategy", "IssueDefault"))
        )
        with _session(tenant_id) as db:
            department_version = _store_model(
                db,
                tenant_id,
                "department",
                department_model,
                department_strategy,
                department_metrics,
                snapshot,
            )
            priority_version = _store_model(
                db,
                tenant_id,
                "priority",
                priority_model,
                priority_strategy,
                priority_metrics,
                snapshot,
            )
            config = db.execute(
                select(MLRoutingConfig).where(MLRoutingConfig.tenant_id == tenant_id)
            ).scalar_one_or_none()
            if config is None:
                config = MLRoutingConfig(tenant_id=tenant_id, classifier_enabled=True)
                db.add(config)
            config.classifier_enabled = True
            result = {
                "department": {
                    "strategy": department_strategy,
                    "model_version_id": department_version,
                    "metrics": department_metrics,
                },
                "priority": {
                    "strategy": priority_strategy,
                    "model_version_id": priority_version,
                    "metrics": priority_metrics,
                },
                "data_snapshot": snapshot,
            }
            db.execute(
                update(JobRun)
                .where(JobRun.id == job_id)
                .values(
                    status="succeeded",
                    stage="done",
                    progress=100,
                    result=result,
                    finished_at=datetime.now(UTC),
                )
            )
            db.commit()
        logger.info(
            "routing_training_complete",
            extra={
                "tenant_id": str(tenant_id),
                "seconds": (datetime.now(UTC) - started).total_seconds(),
            },
        )
    except Exception:
        logger.exception("routing_training_failed", extra={"job_id": str(job_id)})
        _set_job(
            job_id,
            tenant_id,
            status="failed",
            stage="failed",
            error="Routing training failed. Try again or contact support.",
            finished_at=datetime.now(UTC),
        )
