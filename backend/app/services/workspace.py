"""M10 saved views, macros, agent presence and staff notifications."""

import re
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ForbiddenError
from app.models import (
    AgentPresence,
    Customer,
    Macro,
    SavedView,
    StaffNotification,
    Ticket,
    User,
)
from app.services import tickets
from app.services.audit import Actor

ALLOWED_VARIABLES = {
    "customer.first_name",
    "ticket.id",
    "agent.first_name",
}
VARIABLE_RE = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")


def validate_macro(body: str, actions: dict[str, object]) -> None:
    unknown = set(VARIABLE_RE.findall(body)) - ALLOWED_VARIABLES
    if unknown:
        raise AppError(
            "This macro uses unsupported variables.",
            code="invalid_macro_variable",
            details={"variables": sorted(unknown)},
        )
    if set(actions) - {"status", "priority"}:
        raise AppError("Macros can set only status or priority.", code="invalid_macro_action")
    if actions.get("status") not in (None, "in_progress", "waiting_on_customer", "resolved"):
        raise AppError("Pick a valid macro status.", code="invalid_macro_action")
    if actions.get("priority") not in (None, "P1", "P2", "P3", "P4"):
        raise AppError("Pick a valid macro priority.", code="invalid_macro_action")
    if actions.get("status") == "resolved":
        raise AppError(
            "Resolve from the ticket action so a closure code is recorded.",
            code="invalid_macro_action",
        )


async def render_macro(db: AsyncSession, macro: Macro, ticket: Ticket, agent: User) -> str:
    customer = await db.get(Customer, ticket.customer_id)
    values = {
        "customer.first_name": (
            (customer.full_name or "Customer").split()[0] if customer else "Customer"
        ),
        "ticket.id": ticket.display_id,
        "agent.first_name": agent.full_name.split()[0],
    }
    return VARIABLE_RE.sub(lambda match: values[match.group(1)], macro.body_md)


async def apply_macro(
    db: AsyncSession,
    macro: Macro,
    ticket: Ticket,
    agent: User,
    actor: Actor,
    *,
    internal: bool,
) -> None:
    body = await render_macro(db, macro, ticket, agent)
    await tickets.add_comment(db, ticket, body, actor, internal)
    if priority := macro.actions.get("priority"):
        await tickets.set_priority(db, ticket, str(priority), actor)
    if (status := macro.actions.get("status")) and status != ticket.status:
        await tickets.transition(db, ticket, str(status), actor)
    macro.usage_count += 1
    tickets._event(db, ticket, "macro", actor, to_value=macro.title)


async def reset_default_view(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await db.execute(
        update(SavedView)
        .where(SavedView.tenant_id == tenant_id, SavedView.user_id == user_id)
        .values(is_default=False)
    )


async def delete_view(db: AsyncSession, view: SavedView, user_id: uuid.UUID, admin: bool) -> None:
    if view.user_id not in (None, user_id) or (view.user_id is None and not admin):
        raise ForbiddenError("You cannot change this saved view.")
    await db.delete(view)


async def presence(
    db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID, status: str, capacity: int
) -> AgentPresence:
    row = (
        await db.execute(select(AgentPresence).where(AgentPresence.user_id == user_id))
    ).scalar_one_or_none()
    if row is None:
        row = AgentPresence(tenant_id=tenant_id, user_id=user_id, status=status, capacity=capacity)
        db.add(row)
    else:
        row.status = status
        row.capacity = capacity
        row.last_seen_at = func.now()
    await db.flush()
    return row


def notify(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    type_: str,
    ticket_id: uuid.UUID | None,
    **payload: object,
) -> None:
    db.add(
        StaffNotification(
            tenant_id=tenant_id,
            user_id=user_id,
            type=type_,
            ticket_id=ticket_id,
            payload=payload,
        )
    )
