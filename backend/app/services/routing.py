"""Ticket routing: which department a new ticket goes to.

Callers only use `get_router().route(...)`. M6 ships a rule-based router; the M9
classifier will be another `Router` returned here, so callers don't change.
"""

import uuid
from dataclasses import dataclass
from typing import Literal, Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Department, IssueNode

TRIAGE_NAME = "Triage"
TRIAGE_DESCRIPTION = "New tickets that didn't match an issue wait here for a person to route."


@dataclass(frozen=True)
class RouteInput:
    tenant_id: uuid.UUID
    issue_node_id: uuid.UUID | None
    subject: str
    description: str


@dataclass(frozen=True)
class RouteDecision:
    department_id: uuid.UUID
    routed_by: Literal["rule", "model", "human"]
    confidence: float | None
    priority: str | None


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


def get_router() -> Router:
    return RuleRouter()
