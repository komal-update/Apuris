"""Ticket routing: which department a new ticket goes to.

Callers only use `get_router().route(...)`. M6 ships a rule-based router; the M9
classifier will be another `Router` returned here, so callers don't change.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Department, IssueNode, MLRoutingConfig

TRIAGE_NAME = "Triage"
TRIAGE_DESCRIPTION = "New tickets that didn't match an issue wait here for a person to route."


@dataclass(frozen=True)
class RouteInput:
    tenant_id: uuid.UUID
    issue_node_id: uuid.UUID | None
    subject: str
    description: str
    routing_text: str | None = None


@dataclass(frozen=True)
class RouteDecision:
    department_id: uuid.UUID
    routed_by: Literal["rule", "model", "model_low_confidence", "human"]
    confidence: float | None
    priority: str | None
    model_version_id: uuid.UUID | None = None
    priority_model_version_id: uuid.UUID | None = None
    explanation: dict[str, Any] = field(default_factory=dict)
    priority_confidence: float | None = None
    priority_explanation: dict[str, Any] = field(default_factory=dict)
    predicted_department_id: uuid.UUID | None = None


class Router(Protocol):
    async def route(self, db: AsyncSession, ticket: RouteInput) -> RouteDecision: ...


async def triage_department(db: AsyncSession, tenant_id: uuid.UUID) -> Department:
    """The tenant's Triage department, created the first time it's needed."""
    department = (
        await db.execute(select(Department).where(Department.name == TRIAGE_NAME))
    ).scalar_one_or_none()
    if department is None:
        await db.execute(
            insert(Department)
            .values(tenant_id=tenant_id, name=TRIAGE_NAME, description=TRIAGE_DESCRIPTION)
            .on_conflict_do_nothing(index_elements=[Department.tenant_id, Department.name])
        )
        department = (
            await db.execute(select(Department).where(Department.name == TRIAGE_NAME))
        ).scalar_one()
    return department


class RuleRouter:
    """The issue's default department, or Triage when there is no issue or default."""

    async def route(self, db: AsyncSession, ticket: RouteInput) -> RouteDecision:
        node = await db.get(IssueNode, ticket.issue_node_id) if ticket.issue_node_id else None
        if node is not None and node.default_department_id is not None:
            return RouteDecision(
                node.default_department_id,
                "rule",
                node.department_purity,
                node.default_priority,
            )
        triage = await triage_department(db, ticket.tenant_id)
        priority = node.default_priority if node is not None else None
        return RouteDecision(triage.id, "rule", None, priority)


class MLRouter:
    """Calls the isolated classifier, sends low-confidence work to Triage, and fails closed to rules."""

    def __init__(self, fallback: Router | None = None) -> None:
        self.fallback = fallback or RuleRouter()

    async def route(self, db: AsyncSession, ticket: RouteInput) -> RouteDecision:
        config = (
            await db.execute(
                select(MLRoutingConfig).where(MLRoutingConfig.tenant_id == ticket.tenant_id)
            )
        ).scalar_one_or_none()
        enabled = config.classifier_enabled if config else True
        threshold = config.confidence_threshold if config else 0.60
        if not enabled:
            return await self.fallback.route(db, ticket)
        settings = get_settings()
        text = ticket.routing_text or f"{ticket.subject}\n{ticket.description}"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(0.5)) as client:
                response = await client.post(
                    f"{settings.ml_service_url.rstrip('/')}/classify",
                    headers={
                        "X-Apuris-ML-Key": settings.ml_service_token.get_secret_value(),
                        "X-Apuris-Tenant-ID": str(ticket.tenant_id),
                        # During a rolling upgrade, older ML service containers still
                        # authenticate these same internal requests with Relay headers.
                        "X-Relay-ML-Key": settings.ml_service_token.get_secret_value(),
                        "X-Relay-Tenant-ID": str(ticket.tenant_id),
                    },
                    json={
                        "tenant_id": str(ticket.tenant_id),
                        "text": text,
                        "issue_node_id": (
                            str(ticket.issue_node_id) if ticket.issue_node_id else None
                        ),
                    },
                )
                response.raise_for_status()
                body = response.json()
            confidence = float(body["confidence"])
            department_id = uuid.UUID(body["department_id"])
            version = uuid.UUID(body["model_version_id"]) if body.get("model_version_id") else None
            priority_version = (
                uuid.UUID(body["priority_model_version_id"])
                if body.get("priority_model_version_id")
                else None
            )
            priority = body.get("priority")
            department = await db.get(Department, department_id)
            if department is None or not department.is_active:
                raise ValueError("classifier returned an unavailable department")
            explanation = dict(body.get("explanation", {}))
            explanation.update(
                strategy=explanation.get("strategy", "ZeroShot"),
                model_version_id=str(version) if version else None,
            )
            if confidence < threshold:
                triage = await triage_department(db, ticket.tenant_id)
                explanation["routed_by"] = "model_low_confidence"
                return RouteDecision(
                    triage.id,
                    "model_low_confidence",
                    confidence,
                    priority,
                    version,
                    priority_version,
                    explanation,
                    body.get("priority_confidence"),
                    body.get("priority_explanation", {}),
                    department_id,
                )
            explanation["routed_by"] = "model"
            return RouteDecision(
                department_id,
                "model",
                confidence,
                priority,
                version,
                priority_version,
                explanation,
                body.get("priority_confidence"),
                body.get("priority_explanation", {}),
                department_id,
            )
        except Exception:
            # Classifier availability cannot block ticket creation; the existing rule
            # route remains the recovery path until the model service is healthy.
            return await self.fallback.route(db, ticket)


def get_router() -> Router:
    return MLRouter()
