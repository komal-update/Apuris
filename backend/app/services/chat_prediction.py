"""The draft's early zero-shot prediction. Uses the production search embedder."""

import asyncio
import logging
import uuid

from relay_ml.embed import get_embedder
from relay_ml.routing.zeroshot import DepartmentProfile, ZeroShot
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Department, IssueNode
from app.services import help_centre
from app.services.routing import RouteDecision, RouteInput, RuleRouter

logger = logging.getLogger("relay.chat.routing")


async def predict(
    db: AsyncSession, tenant_id: uuid.UUID, node_id: uuid.UUID | None, text: str
) -> tuple[RouteDecision, dict[str, object]]:
    node = await db.get(IssueNode, node_id) if node_id else None
    priority = node.default_priority if node else None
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
    profiles = [
        DepartmentProfile(
            str(d.id),
            " ".join(
                [
                    d.name,
                    d.description or "",
                    *(n.title for n in tree.nodes if n.default_department_id == d.id),
                ]
            ),
        )
        for d in departments
    ]
    try:
        classifier = ZeroShot(get_embedder(get_settings().embedding_model))
        result = await asyncio.wait_for(asyncio.to_thread(classifier.classify, text, profiles), 4)
    except Exception:
        logger.warning("chat_zero_shot_unavailable")
        result = None
    if result:
        return RouteDecision(uuid.UUID(result.label), "model", result.confidence, priority), {
            "terms": result.terms,
            "strategy": "ZeroShot",
        }
    fallback = await RuleRouter().route(db, RouteInput(tenant_id, node_id, "", text))
    return fallback, {"strategy": "RuleRouter"}
