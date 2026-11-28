"""Audit trail. Rows are append-only (the app role cannot UPDATE or DELETE them)."""

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models import AuditLog

ActorType = Literal["user", "customer", "system"]


@dataclass(frozen=True)
class Actor:
    type: ActorType
    id: uuid.UUID | None = None
    ip: str | None = None

    @classmethod
    def system(cls) -> "Actor":
        return cls("system")


def _entry(
    tenant_id: uuid.UUID,
    actor: Actor,
    action: str,
    entity: str | None,
    entity_id: object | None,
    diff: dict[str, Any] | None,
) -> AuditLog:
    return AuditLog(
        tenant_id=tenant_id,
        actor_type=actor.type,
        actor_id=actor.id,
        action=action,
        entity=entity,
        entity_id=str(entity_id) if entity_id is not None else None,
        diff=diff or {},
        ip=actor.ip,
    )


def record(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor: Actor,
    action: str,
    entity: str | None = None,
    entity_id: object | None = None,
    diff: dict[str, Any] | None = None,
) -> None:
    """Add an audit row to the current transaction (committed with the change itself)."""
    db.add(_entry(tenant_id, actor, action, entity, entity_id, diff))


def record_sync(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor: Actor,
    action: str,
    entity: str | None = None,
    entity_id: object | None = None,
    diff: dict[str, Any] | None = None,
) -> None:
    db.add(_entry(tenant_id, actor, action, entity, entity_id, diff))
