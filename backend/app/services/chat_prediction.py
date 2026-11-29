"""The guided-chat draft uses the same configured classifier and fallback as tickets."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Prediction
from app.services.routing import RouteDecision, RouteInput, get_router


async def predict(
    db: AsyncSession, tenant_id: uuid.UUID, node_id: uuid.UUID | None, text: str
) -> tuple[RouteDecision, dict[str, Any]]:
    decision = await get_router().route(
        db,
        RouteInput(
            tenant_id=tenant_id,
            issue_node_id=node_id,
            subject="Chat support request",
            description=text,
            routing_text=text,
        ),
    )
    if decision.routed_by in ("model", "model_low_confidence"):
        db.add(
            Prediction(
                tenant_id=tenant_id,
                task="department",
                label=str(decision.predicted_department_id or decision.department_id),
                confidence=decision.confidence or 0.0,
                model_version_id=decision.model_version_id,
                explanation=decision.explanation,
            )
        )
        if decision.priority:
            db.add(
                Prediction(
                    tenant_id=tenant_id,
                    task="priority",
                    label=decision.priority,
                    confidence=decision.priority_confidence or 0.0,
                    model_version_id=decision.priority_model_version_id,
                    explanation=decision.priority_explanation,
                )
            )
    explanation = decision.explanation or {"strategy": decision.routed_by}
    return decision, explanation
