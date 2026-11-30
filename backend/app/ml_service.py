"""Separate CPU inference API used by backend MLRouter."""

import asyncio
import hmac
import io
import logging
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import joblib  # type: ignore[import-untyped]
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from apuris_ml.embed import get_embedder
from apuris_ml.routing.classifiers import EmbedLR, SupervisedClassifier
from apuris_ml.routing.zeroshot import DepartmentProfile, ZeroShot
from apuris_ml.sla import baseline_risk_score
from apuris_ml.text import redact
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import get_settings
from app.core.tenancy import bind_tenant
from app.models import (
    Department,
    HistoricalTicket,
    IssueNode,
    MLModel,
    ModelVersion,
)
from app.services import help_centre

logger = logging.getLogger("apuris.ml_service")
DB = Depends(get_db)
MODEL_CACHE: OrderedDict[str, Any] = OrderedDict()
MODEL_CACHE_SIZE = 16


class ClassifyIn(BaseModel):
    tenant_id: uuid.UUID
    text: str = Field(min_length=1, max_length=20_000)
    issue_node_id: uuid.UUID | None = None


class SimilarTicket(BaseModel):
    subject: str
    department: str | None
    similarity: float


class ClassifyOut(BaseModel):
    department_id: uuid.UUID
    priority: str | None
    confidence: float
    explanation: dict[str, Any]
    similar_tickets: list[SimilarTicket]
    model_version_id: uuid.UUID | None
    priority_model_version_id: uuid.UUID | None = None
    priority_confidence: float | None = None
    priority_explanation: dict[str, Any] = Field(default_factory=dict)


class SlaRiskIn(BaseModel):
    tenant_id: uuid.UUID
    features: dict[str, float]
    thresholds: dict[str, float] = Field(default_factory=lambda: {"medium": 0.4, "high": 0.7})


class SlaRiskOut(BaseModel):
    probability: float
    band: str
    drivers: list[str]
    model: str


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Triggering the shared embedder's first load in a worker thread keeps probes fast.
    if get_settings().warm_embeddings:
        asyncio.get_running_loop().run_in_executor(
            None, lambda: get_embedder(get_settings().embedding_model).embed(["warm up"])
        )
    yield


app = FastAPI(title="Apuris ML Service", version="0.1.0", lifespan=lifespan)


def _authorize(key: str | None, tenant_header: str | None, tenant_id: uuid.UUID) -> None:
    expected = get_settings().ml_service_token.get_secret_value()
    if not key or not hmac.compare_digest(key, expected):
        raise HTTPException(status_code=401, detail="invalid service credentials")
    if tenant_header != str(tenant_id):
        raise HTTPException(status_code=403, detail="tenant context mismatch")


async def _live_model(
    db: AsyncSession, tenant_id: uuid.UUID, task: str
) -> tuple[uuid.UUID | None, uuid.UUID | None, SupervisedClassifier | None]:
    model = (
        await db.execute(
            select(MLModel).where(MLModel.tenant_id == tenant_id, MLModel.task == task)
        )
    ).scalar_one_or_none()
    if model is None:
        return None, None, None
    version = (
        await db.execute(
            select(ModelVersion).where(
                ModelVersion.model_id == model.id,
                ModelVersion.is_live.is_(True),
            )
        )
    ).scalar_one_or_none()
    if version is None or not version.artifact_uri:
        return model.id, version.id if version else None, None
    cached = MODEL_CACHE.get(str(version.id))
    if cached is None:
        from app.core.storage import get_object_store

        body = b"".join(get_object_store().open(version.artifact_uri))
        cached = await asyncio.to_thread(joblib.load, io.BytesIO(body))
        if isinstance(cached, EmbedLR):
            cached.embedder = get_embedder(get_settings().embedding_model)
        MODEL_CACHE[str(version.id)] = cached
    MODEL_CACHE.move_to_end(str(version.id))
    while len(MODEL_CACHE) > MODEL_CACHE_SIZE:
        MODEL_CACHE.popitem(last=False)
    return model.id, version.id, cached


async def _profiles(db: AsyncSession, tenant_id: uuid.UUID) -> list[DepartmentProfile]:
    departments = list(
        (
            await db.scalars(
                select(Department)
                .where(Department.is_active.is_(True), Department.name != "Triage")
                .order_by(Department.name, Department.id)
            )
        ).all()
    )
    tree = await help_centre.published_tree(db)
    return [
        DepartmentProfile(
            str(department.id),
            " ".join(
                [
                    department.name,
                    department.description or "",
                    *(
                        node.title
                        for node in tree.nodes
                        if node.default_department_id == department.id
                    ),
                ]
            ),
        )
        for department in departments
    ]


async def _similar_tickets(
    db: AsyncSession, text: str, departments: dict[uuid.UUID, str]
) -> list[SimilarTicket]:
    from app.services.embeddings import embed_sync

    vector = (await asyncio.to_thread(embed_sync, [text]))[0]
    rows = (
        await db.execute(
            select(
                HistoricalTicket.subject,
                HistoricalTicket.department_id,
                HistoricalTicket.embedding.cosine_distance(vector).label("distance"),
            )
            .where(
                HistoricalTicket.resolved_at.is_not(None), HistoricalTicket.embedding.is_not(None)
            )
            .order_by(HistoricalTicket.embedding.cosine_distance(vector))
            .limit(2)
        )
    ).all()
    return [
        SimilarTicket(
            subject=redact(subject or "Resolved support request")[:200],
            department=departments.get(department_id),
            similarity=max(0.0, min(1.0, 1.0 - float(distance))),
        )
        for subject, department_id, distance in rows
    ]


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/sla-risk", response_model=SlaRiskOut)
async def sla_risk(
    body: SlaRiskIn,
    service_key: str | None = Header(default=None, alias="X-Apuris-ML-Key"),
    tenant_header: str | None = Header(default=None, alias="X-Apuris-Tenant-ID"),
    legacy_service_key: str | None = Header(default=None, alias="X-Relay-ML-Key"),
    legacy_tenant_header: str | None = Header(default=None, alias="X-Relay-Tenant-ID"),
) -> SlaRiskOut:
    _authorize(
        service_key or legacy_service_key,
        tenant_header or legacy_tenant_header,
        body.tenant_id,
    )
    if not 0 <= body.thresholds.get("medium", -1) < body.thresholds.get("high", 2) <= 1:
        raise HTTPException(status_code=422, detail="invalid risk thresholds")
    probability = baseline_risk_score(body.features)
    band = (
        "high"
        if probability >= body.thresholds["high"]
        else ("medium" if probability >= body.thresholds["medium"] else "low")
    )
    used = round(body.features.get("fraction_used", 0) * 100)
    remaining = round(body.features.get("minutes_remaining", 0))
    return SlaRiskOut(
        probability=probability,
        band=band,
        drivers=[f"{used}% of SLA time used", f"{remaining} minutes remain"],
        model="global_logistic_baseline",
    )


@app.post("/classify", response_model=ClassifyOut)
async def classify(
    body: ClassifyIn,
    db: AsyncSession = DB,
    service_key: str | None = Header(default=None, alias="X-Apuris-ML-Key"),
    tenant_header: str | None = Header(default=None, alias="X-Apuris-Tenant-ID"),
    legacy_service_key: str | None = Header(default=None, alias="X-Relay-ML-Key"),
    legacy_tenant_header: str | None = Header(default=None, alias="X-Relay-Tenant-ID"),
) -> ClassifyOut:
    _authorize(
        service_key or legacy_service_key,
        tenant_header or legacy_tenant_header,
        body.tenant_id,
    )
    await bind_tenant(db, body.tenant_id)
    _department_model, department_version, classifier = await _live_model(
        db, body.tenant_id, "department"
    )
    profiles = await _profiles(db, body.tenant_id)
    text = redact(body.text)
    if classifier is None:
        temperature = 0.08
        if department_version:
            version = await db.get(ModelVersion, department_version)
            if version:
                zero_metrics = version.metrics.get("ZeroShot", {})
                temperature = float(zero_metrics.get("temperature", temperature))
        result = await asyncio.wait_for(
            asyncio.to_thread(
                ZeroShot(get_embedder(get_settings().embedding_model), temperature).classify,
                text,
                profiles,
            ),
            timeout=0.45,
        )
        strategy = "ZeroShot"
    else:
        result = await asyncio.wait_for(asyncio.to_thread(classifier.classify, text), timeout=0.45)
        strategy = classifier.strategy
    if result is None:
        raise HTTPException(status_code=503, detail="no departments or usable classification")
    department_id = uuid.UUID(result.label)
    if not any(profile.label == result.label for profile in profiles):
        raise HTTPException(status_code=503, detail="classifier selected an unavailable department")

    _priority_model, priority_version, priority_classifier = await _live_model(
        db, body.tenant_id, "priority"
    )
    priority: str | None = None
    priority_confidence: float | None = None
    priority_explanation: dict[str, Any] = {}
    if priority_classifier is not None:
        priority_result = await asyncio.wait_for(
            asyncio.to_thread(priority_classifier.classify, text), timeout=0.45
        )
        if priority_result and priority_result.label in ("P1", "P2", "P3", "P4"):
            priority = priority_result.label
            priority_confidence = priority_result.confidence
            priority_explanation = {
                "terms": priority_result.terms,
                "strategy": priority_classifier.strategy,
            }
    if priority is None and body.issue_node_id:
        node = await db.get(IssueNode, body.issue_node_id)
        priority = node.default_priority if node else None
    if priority is None:
        priority = "P3"

    department_names = {row.id: row.name for row in (await db.scalars(select(Department))).all()}
    similar = await _similar_tickets(db, text, department_names)
    return ClassifyOut(
        department_id=department_id,
        priority=priority,
        confidence=result.confidence,
        explanation={
            "terms": result.terms,
            "strategy": strategy,
            "similar_tickets": [row.model_dump() for row in similar],
        },
        similar_tickets=similar,
        model_version_id=department_version,
        priority_model_version_id=priority_version,
        priority_confidence=priority_confidence,
        priority_explanation=priority_explanation,
    )
