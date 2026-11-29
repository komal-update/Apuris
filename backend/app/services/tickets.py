"""Tickets (M6). The only place that changes a ticket.

Every change writes a `ticket_event` (plus a copy in `domain_event`) in the same
transaction. Status changes go through `transition()`, which checks the state machine
(docs/decisions/0010-ticket-state-machine.md) and who is allowed to make the move.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import case, false, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, ForbiddenError, NotFoundError
from app.core.storage import PresignedPost, get_object_store
from app.models import (
    AgentPresence,
    Attachment,
    ChatMessage,
    ClosureCode,
    Customer,
    Department,
    DomainEvent,
    FeedbackLabel,
    IssueNode,
    IssueTreeVersion,
    NotificationOutbox,
    Prediction,
    SlaRisk,
    SlaTimer,
    StaffNotification,
    StaffNotificationPreference,
    Tenant,
    Ticket,
    TicketComment,
    TicketEvent,
    TicketLink,
    User,
)
from app.services import notifications, sla_engine
from app.services.audit import Actor
from app.services.routing import RouteDecision, RouteInput, get_router

DEFAULT_PRIORITY = "P3"
REOPEN_WINDOW = timedelta(days=7)
AUTO_CLOSE_AFTER = timedelta(days=7)
MAX_FILES = 5
MAX_FILE_BYTES = 10 * 1024 * 1024
FILE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


async def _notify_staff(db: AsyncSession, user: User, ticket: Ticket, type_: str) -> None:
    payload = {"display_id": ticket.display_id, "subject": ticket.subject}
    db.add(
        StaffNotification(
            tenant_id=ticket.tenant_id,
            user_id=user.id,
            type=type_,
            ticket_id=ticket.id,
            payload=payload,
        )
    )
    preference = (
        await db.execute(
            select(StaffNotificationPreference).where(
                StaffNotificationPreference.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    field = {
        "assigned": "assignment_email",
        "customer_reply": "customer_reply_email",
        "mention": "mention_email",
        "escalation": "escalation_email",
    }[type_]
    if preference is not None and not bool(getattr(preference, field)):
        return
    tenant = await db.get(Tenant, ticket.tenant_id)
    if tenant is None:
        return
    settings = get_settings()
    db.add(
        NotificationOutbox(
            tenant_id=ticket.tenant_id,
            to=user.email,
            template=f"staff_{type_}",
            payload={
                "tenant_name": tenant.name,
                "brand_color": tenant.brand_color or "#4f46e5",
                "customer_name": user.full_name.split()[0],
                "display_id": ticket.display_id,
                "subject": ticket.subject,
                "link": f"{settings.console_base_url}/tickets/{ticket.id}",
            },
        )
    )


# (from, to) -> who may make the move. Ownership (customers) and the ticket:write
# permission (staff) are checked by the caller before it gets here.
TRANSITIONS: dict[tuple[str, str], set[str]] = {
    ("submitted", "with_team"): {"system", "user"},
    ("with_team", "in_progress"): {"user"},
    ("in_progress", "waiting_on_customer"): {"user"},
    ("waiting_on_customer", "in_progress"): {"user", "system"},
    ("in_progress", "resolved"): {"user", "customer"},
    ("waiting_on_customer", "resolved"): {"user", "customer"},
    ("resolved", "in_progress"): {"user", "customer"},  # reopen, within 7 days
    ("resolved", "closed"): {"user", "customer", "system"},
}


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class FileRef:
    file_key: str
    original_name: str


@dataclass
class NewTicket:
    subject: str
    description: str
    issue_node_id: uuid.UUID | None = None
    priority: str | None = None
    channel: str = "portal"
    steps_tried: list[str] = field(default_factory=list)
    chat_session_id: str | None = None
    transcript_ref: str | None = None
    confirmed_summary: str | None = None
    chat_path: list[str] | None = None
    user_summary: str | None = None
    attachments: list[FileRef] = field(default_factory=list)


# --- Events ---------------------------------------------------------------------------


def _event(
    db: AsyncSession,
    ticket: Ticket,
    type_: str,
    actor: Actor,
    from_value: str | None = None,
    to_value: str | None = None,
) -> None:
    ticket.updated_at = now()
    ticket.revision = (ticket.revision or 0) + 1
    db.add(
        TicketEvent(
            tenant_id=ticket.tenant_id,
            ticket_id=ticket.id,
            type=type_,
            from_value=from_value,
            to_value=to_value,
            actor_type=actor.type,
            actor_id=actor.id,
            at=now(),
        )
    )
    db.add(
        DomainEvent(
            tenant_id=ticket.tenant_id,
            type=f"ticket.{type_}",
            payload={
                "ticket_id": str(ticket.id),
                "from": from_value,
                "to": to_value,
                "actor_type": actor.type,
                "actor_id": str(actor.id) if actor.id else None,
                "revision": ticket.revision,
                "department_id": str(ticket.department_id) if ticket.department_id else None,
                "priority": ticket.priority,
                "status": ticket.status,
            },
        )
    )


# --- Lookups --------------------------------------------------------------------------


async def get(db: AsyncSession, ticket_id: uuid.UUID) -> Ticket:
    ticket = await db.get(Ticket, ticket_id)
    if ticket is None:
        raise NotFoundError("Ticket not found.")
    return ticket


def ensure_staff_scope(
    ticket: Ticket, *, department_id: uuid.UUID | None, global_access: bool
) -> None:
    if not global_access and (department_id is None or ticket.department_id != department_id):
        # Deliberately indistinguishable from a missing/cross-tenant ticket.
        raise NotFoundError("Ticket not found.")


async def get_for_customer(
    db: AsyncSession, ticket_id: uuid.UUID, customer_id: uuid.UUID
) -> Ticket:
    ticket = await get(db, ticket_id)
    if ticket.customer_id != customer_id:
        # Same answer as a missing ticket, so IDs can't be probed.
        raise NotFoundError("Ticket not found.")
    return ticket


async def issue_path(db: AsyncSession, node_id: uuid.UUID | None) -> list[IssueNode]:
    """Category, group and issue for a leaf (empty without one)."""
    path: list[IssueNode] = []
    current = await db.get(IssueNode, node_id) if node_id else None
    while current is not None:
        path.insert(0, current)
        current = await db.get(IssueNode, current.parent_id) if current.parent_id else None
    return path


async def _published_leaf(db: AsyncSession, node_id: uuid.UUID) -> IssueNode:
    node = await db.get(IssueNode, node_id)
    version = await db.get(IssueTreeVersion, node.version_id) if node else None
    if node is None or node.depth != 3 or not node.is_active or version is None:
        raise AppError("Pick an issue from the help centre.", code="invalid_issue")
    if version.status != "published":
        raise AppError("Pick an issue from the help centre.", code="invalid_issue")
    return node


# --- Attachments ----------------------------------------------------------------------


def _attachment_prefix(tenant_id: uuid.UUID) -> str:
    return f"tenants/{tenant_id}/attachments/"


def _mime_for(name: str) -> str:
    mime = FILE_TYPES.get(Path(name).suffix.lower())
    if mime is None:
        raise AppError("Attach images (PNG, JPG, GIF, WebP) or PDFs.", code="unsupported_file")
    return mime


def presign_attachment(
    tenant_id: uuid.UUID, filename: str, size_bytes: int, *, scope: str = ""
) -> tuple[str, PresignedPost, int]:
    mime = _mime_for(filename)
    if size_bytes > MAX_FILE_BYTES:
        raise AppError("Files can be up to 10 MB.", code="file_too_large")
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).name).strip("._")[-120:] or "file"
    key = f"{_attachment_prefix(tenant_id)}{scope}{uuid.uuid4().hex}/{safe}"
    expires = 15 * 60
    return (
        key,
        get_object_store().presign_post(key, mime, MAX_FILE_BYTES, expires),
        expires,
    )


async def attach(
    db: AsyncSession,
    ticket: Ticket,
    files: list[FileRef],
    actor: Actor,
    comment_id: uuid.UUID | None = None,
) -> list[Attachment]:
    if len(files) > MAX_FILES:
        raise AppError(f"Attach up to {MAX_FILES} files.", code="too_many_files")
    added = []
    for ref in files:
        if (
            not ref.file_key.startswith(_attachment_prefix(ticket.tenant_id))
            or ".." in ref.file_key
        ):
            raise AppError("That file doesn't belong to this workspace.", code="invalid_file_key")
        mime = _mime_for(ref.original_name)
        size = get_object_store().size(ref.file_key)
        if size is None:
            raise AppError(
                "We can't find an uploaded file. Upload it again.",
                code="upload_missing",
            )
        if size > MAX_FILE_BYTES:
            raise AppError("Files can be up to 10 MB.", code="file_too_large")
        taken = await db.execute(select(Attachment.id).where(Attachment.file_key == ref.file_key))
        if taken.first() is not None:
            raise AppError("That file is already attached.", code="file_already_attached")
        attachment = Attachment(
            tenant_id=ticket.tenant_id,
            ticket_id=ticket.id,
            comment_id=comment_id,
            file_key=ref.file_key,
            original_name=Path(ref.original_name).name[:255],
            mime_type=mime,
            size_bytes=size,
            uploaded_by_type=actor.type,
            uploaded_by_id=actor.id,
        )
        db.add(attachment)
        added.append(attachment)
        _event(db, ticket, "attachment", actor, to_value=attachment.original_name)
    await db.flush()
    return added


async def list_attachments(
    db: AsyncSession, ticket_id: uuid.UUID, include_internal: bool
) -> list[Attachment]:
    query = select(Attachment).where(Attachment.ticket_id == ticket_id)
    if not include_internal:
        internal = select(TicketComment.id).where(TicketComment.is_internal.is_(True))
        query = query.where(
            or_(Attachment.comment_id.is_(None), Attachment.comment_id.not_in(internal))
        )
    return list((await db.execute(query.order_by(Attachment.created_at))).scalars())


async def get_attachment(
    db: AsyncSession, ticket: Ticket, attachment_id: uuid.UUID, include_internal: bool
) -> Attachment:
    for attachment in await list_attachments(db, ticket.id, include_internal):
        if attachment.id == attachment_id:
            return attachment
    raise NotFoundError("Attachment not found.")


# --- Create ---------------------------------------------------------------------------


async def _next_number(db: AsyncSession, tenant: Tenant) -> tuple[int, str]:
    # The row lock this UPDATE takes keeps numbers unique under concurrent creates.
    row = (
        await db.execute(
            update(Tenant)
            .where(Tenant.id == tenant.id)
            .values(ticket_seq=Tenant.ticket_seq + 1)
            .returning(Tenant.ticket_seq, Tenant.ticket_prefix)
        )
    ).one()
    prefix = row.ticket_prefix or tenant.slug.replace("-", "")[:2].upper()
    return row.ticket_seq, f"{prefix}-{row.ticket_seq}"


async def _start_sla(db: AsyncSession, ticket: Ticket) -> SlaTimer | None:
    """Create business-time deadlines for the ticket's priority policy."""
    return await sla_engine.create_timers(db, ticket)


async def create(
    db: AsyncSession,
    tenant: Tenant,
    customer: Customer,
    data: NewTicket,
    actor: Actor,
    *,
    route_preview: RouteDecision | None = None,
) -> Ticket:
    node = await _published_leaf(db, data.issue_node_id) if data.issue_node_id else None
    if len(data.attachments) > MAX_FILES:
        raise AppError(f"Attach up to {MAX_FILES} files.", code="too_many_files")
    path = await issue_path(db, node.id) if node else []
    routing_text = " > ".join(item.title for item in path)
    routing_text += "\n" + (data.user_summary or data.description)
    if data.chat_session_id:
        try:
            chat_id = uuid.UUID(data.chat_session_id)
        except ValueError:
            chat_id = None
        if chat_id:
            customer_messages = await db.scalars(
                select(ChatMessage.content_redacted)
                .where(ChatMessage.session_id == chat_id, ChatMessage.sender == "customer")
                .order_by(ChatMessage.sequence)
            )
            routing_text += "\n" + " ".join(list(customer_messages)[:20])[:500]
    decision = route_preview or await get_router().route(
        db,
        RouteInput(tenant.id, data.issue_node_id, data.subject, data.description, routing_text),
    )
    number, display_id = await _next_number(db, tenant)
    ticket = Ticket(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        number=number,
        display_id=display_id,
        customer_id=customer.id,
        issue_node_id=node.id if node else None,
        department_id=decision.department_id,
        subject=data.subject.strip(),
        description=data.description.strip(),
        priority=data.priority or decision.priority or DEFAULT_PRIORITY,
        status="submitted",
        channel=data.channel,
        routed_by=decision.routed_by,
        routing_confidence=decision.confidence,
        source_payload={
            "issue_path": [n.title for n in path],
            **(
                {"path": data.chat_path, "user_summary": data.user_summary}
                if data.chat_path is not None
                else {}
            ),
            "issue_lineage_id": str(node.lineage_id) if node else None,
            "steps_tried": data.steps_tried,
            "chat_session_id": data.chat_session_id,
            "transcript_ref": data.transcript_ref,
            "confirmed_summary": data.confirmed_summary,
        },
        created_at=now(),
    )
    db.add(ticket)
    await db.flush()
    if decision.routed_by in ("model", "model_low_confidence"):
        db.add(
            Prediction(
                tenant_id=tenant.id,
                ticket_id=ticket.id,
                model_version_id=decision.model_version_id,
                task="department",
                label=str(decision.predicted_department_id or decision.department_id),
                confidence=decision.confidence or 0.0,
                explanation=decision.explanation,
            )
        )
        if decision.priority:
            db.add(
                Prediction(
                    tenant_id=tenant.id,
                    ticket_id=ticket.id,
                    model_version_id=decision.priority_model_version_id,
                    task="priority",
                    label=decision.priority,
                    confidence=decision.priority_confidence or 0.0,
                    explanation=decision.priority_explanation,
                )
            )
    _event(db, ticket, "created", actor, to_value=ticket.display_id)
    department = await db.get(Department, decision.department_id)
    team = department.name if department else "support"
    _event(db, ticket, "routed", Actor.system(), to_value=team)
    if department and department.round_robin_enabled:
        await _round_robin(db, ticket, department)
    first_timer = await _start_sla(db, ticket)
    await attach(db, ticket, data.attachments, actor)
    await transition(db, ticket, "with_team", Actor.system())
    due = first_timer.due_at.strftime("%d %b %Y, %H:%M UTC") if first_timer else "soon"
    if await notifications.enabled(db, customer, "ticket_updates"):
        notifications.queue(
            db, "ticket_created", tenant, ticket, customer, team=team, first_reply_due=due
        )
    await db.flush()
    return ticket


async def _round_robin(db: AsyncSession, ticket: Ticket, department: Department) -> None:
    active = ("submitted", "with_team", "in_progress", "waiting_on_customer")
    load = (
        select(func.count(Ticket.id))
        .where(Ticket.assignee_id == User.id, Ticket.status.in_(active))
        .correlate(User)
        .scalar_subquery()
    )
    candidate = (
        await db.execute(
            select(User, AgentPresence)
            .join(AgentPresence, AgentPresence.user_id == User.id)
            .where(
                User.department_id == department.id,
                User.is_active.is_(True),
                AgentPresence.status == "online",
                load < AgentPresence.capacity,
            )
            .order_by(load, AgentPresence.last_assigned_at.asc().nulls_first(), User.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
    ).first()
    if candidate is None:
        return
    user, presence = candidate
    ticket.assignee_id = user.id
    presence.last_assigned_at = now()
    _event(db, ticket, "assigned", Actor.system(), to_value=user.full_name)
    await _notify_staff(db, user, ticket, "assigned")


# --- Status ---------------------------------------------------------------------------


async def _mark_timer(db: AsyncSession, ticket: Ticket, kind: str, met: datetime | None) -> None:
    if met is not None:
        await sla_engine.stop(db, ticket, kind, met)


async def transition(
    db: AsyncSession,
    ticket: Ticket,
    to: str,
    actor: Actor,
    reason: str | None = None,
    *,
    closure_code_id: uuid.UUID | None = None,
    resolution_note: str | None = None,
) -> Ticket:
    old = ticket.status
    allowed = TRANSITIONS.get((old, to))
    if allowed is None:
        raise AppError(
            f"A ticket can't go from {old} to {to}.",
            code="invalid_transition",
            status_code=409,
            details={"from": old, "to": to},
        )
    if actor.type not in allowed:
        raise ForbiddenError("You can't make this change.", code="transition_not_allowed")
    reopening = old == "resolved" and to == "in_progress"
    if reopening and actor.type == "customer" and not (reason and reason.strip()):
        raise AppError("Tell us why you are reopening this ticket.", code="reopen_reason_required")
    if reopening and ticket.resolved_at and now() - ticket.resolved_at > REOPEN_WINDOW:
        raise AppError(
            "Tickets can be reopened for 7 days after they're resolved.",
            code="reopen_window_passed",
            status_code=409,
        )
    if to == "resolved":
        if actor.type == "user" and closure_code_id is None:
            raise AppError("Choose a closure code.", code="closure_code_required")
        if actor.type == "customer" and closure_code_id is None:
            closure_code_id = (
                await db.execute(
                    select(ClosureCode.id).where(ClosureCode.name == "Customer guided")
                )
            ).scalar_one_or_none()
        closure = await db.get(ClosureCode, closure_code_id) if closure_code_id else None
        if closure is None or not closure.is_active:
            raise AppError("Choose an active closure code.", code="invalid_closure_code")
        ticket.closure_code_id = closure.id
        ticket.resolution_note = resolution_note.strip() if resolution_note else None

    ticket.status = to
    if to == "waiting_on_customer":
        await sla_engine.set_waiting(db, ticket, True, now())
    elif old == "waiting_on_customer" and to == "in_progress":
        await sla_engine.set_waiting(db, ticket, False, now())
    if to == "resolved":
        ticket.resolved_at = now()
        ticket.resolution_business_minutes = await sla_engine.elapsed_business_minutes(
            db, ticket, ticket.created_at, ticket.resolved_at
        )
        await _mark_timer(db, ticket, "resolution", ticket.resolved_at)
    if reopening:
        ticket.resolved_at = None
        ticket.resolution_business_minutes = None
        ticket.closure_code_id = None
        ticket.resolution_note = None
        ticket.source_payload = {
            **ticket.source_payload,
            "reopen_count": int(ticket.source_payload.get("reopen_count", 0)) + 1,
        }
        await db.execute(
            update(SlaTimer)
            .where(SlaTimer.ticket_id == ticket.id, SlaTimer.kind == "resolution")
            .values(
                met_at=None,
                breached=False,
                paused_at=None,
                cycle=SlaTimer.cycle + 1,
            )
        )
        await sla_engine.recompute_timers(db, ticket)
    if to == "closed":
        ticket.closed_at = now()
    _event(db, ticket, "status", actor, old, to)
    if reopening and actor.type == "customer":
        db.add(
            DomainEvent(
                tenant_id=ticket.tenant_id,
                type="ticket.reopen_reason",
                payload={"ticket_id": str(ticket.id), "reason": reason.strip() if reason else ""},
            )
        )

    template = {
        "waiting_on_customer": "waiting_on_customer",
        "resolved": "resolved",
    }.get(to)
    if reopening:
        template = "reopened"
    if template:
        tenant = await db.get(Tenant, ticket.tenant_id)
        customer = await db.get(Customer, ticket.customer_id)
        if tenant and customer and await notifications.enabled(db, customer, "ticket_updates"):
            notifications.queue(db, template, tenant, ticket, customer)
        if (
            to == "resolved"
            and tenant
            and customer
            and await notifications.enabled(db, customer, "csat_requests")
        ):
            token = notifications.csat_token(tenant.id, ticket.id, customer.id)
            settings = get_settings()
            url = (
                f"{settings.portal_scheme}://{tenant.slug}.{settings.portal_base_domain}"
                f"/rating?csat={token}"
            )
            notifications.queue(db, "csat_request", tenant, ticket, customer, rating_link=url)
    await db.flush()
    return ticket


async def close_stale_resolved(db: AsyncSession) -> int:
    """Close tickets resolved more than 7 days ago. Returns how many were closed."""
    stale = await db.execute(
        select(Ticket).where(
            Ticket.status == "resolved", Ticket.resolved_at < now() - AUTO_CLOSE_AFTER
        )
    )
    tickets = list(stale.scalars())
    for ticket in tickets:
        await transition(db, ticket, "closed", Actor.system())
    return len(tickets)


# --- Staff changes --------------------------------------------------------------------


async def assign(
    db: AsyncSession, ticket: Ticket, assignee_id: uuid.UUID | None, actor: Actor
) -> Ticket:
    old = await db.get(User, ticket.assignee_id) if ticket.assignee_id else None
    new = await db.get(User, assignee_id) if assignee_id else None
    if assignee_id and (new is None or not new.is_active):
        raise AppError("Pick an active teammate.", code="invalid_assignee")
    ticket.assignee_id = assignee_id
    _event(
        db,
        ticket,
        "assigned",
        actor,
        old.full_name if old else None,
        new.full_name if new else None,
    )
    if new and new.id != actor.id:
        await _notify_staff(db, new, ticket, "assigned")
    await db.flush()
    return ticket


async def _prediction(db: AsyncSession, ticket_id: uuid.UUID, task: str) -> Prediction | None:
    return (
        await db.execute(
            select(Prediction)
            .where(Prediction.ticket_id == ticket_id, Prediction.task == task)
            .order_by(Prediction.at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _feedback(
    db: AsyncSession,
    ticket: Ticket,
    prediction: Prediction | None,
    task: str,
    correct_label: str,
    source: str,
    actor: Actor,
    reason: str | None = None,
) -> None:
    if actor.id is None:
        return
    predicted = prediction.label if prediction else correct_label
    db.add(
        FeedbackLabel(
            tenant_id=ticket.tenant_id,
            ticket_id=ticket.id,
            prediction_id=prediction.id if prediction else None,
            task=task,
            predicted_label=predicted,
            correct_label=correct_label,
            source=source,
            actor_id=actor.id,
            reason=reason.strip() if reason else None,
        )
    )


async def set_department(
    db: AsyncSession,
    ticket: Ticket,
    department_id: uuid.UUID,
    actor: Actor,
    *,
    reason: str | None = None,
    source: str = "reroute",
) -> Ticket:
    new = await db.get(Department, department_id)
    if new is None:
        raise AppError("Pick a department.", code="invalid_department")
    old = await db.get(Department, ticket.department_id) if ticket.department_id else None
    prediction = await _prediction(db, ticket.id, "department")
    if old and old.id == new.id and source != "review":
        return ticket
    ticket.department_id = new.id
    ticket.routed_by = "human"
    ticket.routing_confidence = None
    _event(db, ticket, "routed", actor, old.name if old else None, new.name)
    await sla_engine.recompute_timers(db, ticket)
    if prediction is not None or source in ("triage_assign", "review"):
        _feedback(db, ticket, prediction, "department", str(new.id), source, actor, reason)
    await db.flush()
    return ticket


async def set_priority(db: AsyncSession, ticket: Ticket, priority: str, actor: Actor) -> Ticket:
    old = ticket.priority
    if old == priority:
        return ticket
    ticket.priority = priority
    prediction = await _prediction(db, ticket.id, "priority")
    await sla_engine.recompute_timers(db, ticket)
    _event(db, ticket, "priority", actor, old, priority)
    if prediction is not None:
        _feedback(db, ticket, prediction, "priority", priority, "priority_change", actor)
    await db.flush()
    return ticket


async def accept_routing(db: AsyncSession, ticket: Ticket, actor: Actor) -> Ticket:
    if ticket.department_id is None:
        raise AppError("This ticket has no department to accept.", code="invalid_department")
    prediction = await _prediction(db, ticket.id, "department")
    if prediction is None:
        raise AppError("This ticket has no model route to review.", code="prediction_missing")
    _feedback(db, ticket, prediction, "department", str(ticket.department_id), "review", actor)
    _event(db, ticket, "reviewed", actor, to_value="routing accepted")
    await db.flush()
    return ticket


async def link_ticket(
    db: AsyncSession, ticket: Ticket, linked: Ticket, type_: str, actor: Actor
) -> TicketLink:
    if ticket.id == linked.id:
        raise AppError("A ticket cannot link to itself.", code="invalid_ticket_link")
    left, right = sorted((ticket.id, linked.id), key=str)
    existing = (
        await db.execute(
            select(TicketLink).where(
                TicketLink.ticket_id == left,
                TicketLink.linked_ticket_id == right,
                TicketLink.type == type_,
            )
        )
    ).scalar_one_or_none()
    if existing:
        return existing
    link = TicketLink(
        tenant_id=ticket.tenant_id,
        ticket_id=left,
        linked_ticket_id=right,
        type=type_,
    )
    db.add(link)
    _event(db, ticket, "linked", actor, to_value=f"{type_}:{linked.display_id}")
    await db.flush()
    return link


async def merge_duplicate(
    db: AsyncSession, target: Ticket, duplicate: Ticket, actor: Actor
) -> Ticket:
    if target.id == duplicate.id:
        raise AppError("A ticket cannot be merged into itself.", code="invalid_merge")
    if duplicate.status == "closed":
        raise AppError(
            "The duplicate ticket is already closed.", code="ticket_closed", status_code=409
        )
    await link_ticket(db, target, duplicate, "duplicate", actor)
    await db.execute(
        update(TicketComment)
        .where(TicketComment.ticket_id == duplicate.id)
        .values(ticket_id=target.id)
    )
    await db.execute(
        update(Attachment).where(Attachment.ticket_id == duplicate.id).values(ticket_id=target.id)
    )
    code_id = (
        await db.execute(select(ClosureCode.id).where(ClosureCode.name == "Duplicate"))
    ).scalar_one()
    if duplicate.status == "with_team":
        await transition(db, duplicate, "in_progress", actor)
    if duplicate.status in ("in_progress", "waiting_on_customer"):
        await transition(
            db,
            duplicate,
            "resolved",
            actor,
            closure_code_id=code_id,
            resolution_note=f"Merged into {target.display_id}",
        )
    if duplicate.status == "resolved":
        duplicate.closure_code_id = code_id
        duplicate.resolution_note = f"Merged into {target.display_id}"
        await transition(db, duplicate, "closed", actor)
    _event(db, target, "merged", actor, duplicate.display_id, target.display_id)
    await db.flush()
    return target


# --- Comments -------------------------------------------------------------------------


async def list_comments(
    db: AsyncSession, ticket_id: uuid.UUID, include_internal: bool
) -> list[TicketComment]:
    query = select(TicketComment).where(TicketComment.ticket_id == ticket_id)
    if not include_internal:
        query = query.where(TicketComment.is_internal.is_(False))
    return list((await db.execute(query.order_by(TicketComment.created_at))).scalars())


async def add_comment(
    db: AsyncSession,
    ticket: Ticket,
    body: str,
    actor: Actor,
    is_internal: bool = False,
    files: list[FileRef] | None = None,
) -> TicketComment:
    if ticket.status == "closed":
        raise AppError("This ticket is closed.", code="ticket_closed", status_code=409)
    if is_internal and actor.type != "user":
        raise ForbiddenError("Only staff can write internal notes.")
    comment = TicketComment(
        id=uuid.uuid4(),
        tenant_id=ticket.tenant_id,
        ticket_id=ticket.id,
        author_type=actor.type,
        author_id=actor.id,
        body_md=body.strip(),
        is_internal=is_internal,
        created_at=now(),
    )
    db.add(comment)
    await db.flush()
    _event(db, ticket, "comment", actor, to_value="internal" if is_internal else "public")
    await attach(db, ticket, files or [], actor, comment.id)

    if actor.type == "user" and not is_internal and ticket.first_responded_at is None:
        ticket.first_responded_at = comment.created_at
        ticket.first_response_business_minutes = await sla_engine.elapsed_business_minutes(
            db, ticket, ticket.created_at, comment.created_at
        )
        await _mark_timer(db, ticket, "first_response", comment.created_at)
        tenant = await db.get(Tenant, ticket.tenant_id)
        customer = await db.get(Customer, ticket.customer_id)
        if tenant and customer and await notifications.enabled(db, customer, "ticket_updates"):
            notifications.queue(db, "first_reply", tenant, ticket, customer)
    if actor.type == "customer" and ticket.status == "waiting_on_customer":
        await transition(db, ticket, "in_progress", Actor.system())
    if actor.type == "customer" and ticket.assignee_id:
        assignee = await db.get(User, ticket.assignee_id)
        if assignee:
            await _notify_staff(db, assignee, ticket, "customer_reply")
    if actor.type == "user" and is_internal:
        mentioned = {part.casefold() for part in re.findall(r"@([\w.-]+)", body)}
        if mentioned:
            members = await db.scalars(select(User).where(User.is_active.is_(True)))
            for member in members:
                handles = {
                    member.email.split("@", 1)[0].casefold(),
                    member.full_name.split()[0].casefold(),
                }
                if mentioned & handles and member.id != actor.id:
                    await _notify_staff(db, member, ticket, "mention")
    await db.flush()
    return comment


# --- Lists ----------------------------------------------------------------------------


@dataclass
class TicketFilters:
    status: str | None = None
    department_id: uuid.UUID | None = None
    priority: str | None = None
    assignee_id: uuid.UUID | None = None
    unassigned: bool = False
    created_from: datetime | None = None
    created_to: datetime | None = None
    q: str | None = None
    customer_id: uuid.UUID | None = None
    open_first: bool = False
    channel: str | None = None
    low_confidence: bool = False
    risk_band: str | None = None
    department_scope: uuid.UUID | None = None
    global_access: bool = True
    open_only: bool = False
    sort: str = "created"


async def list_tickets(
    db: AsyncSession, filters: TicketFilters, cursor: int | None, limit: int
) -> tuple[list[Ticket], int | None]:
    """List tickets with a ticket-number cursor, or an encoded offset for deadline order."""
    query = select(Ticket)
    f = filters
    if f.status:
        query = query.where(Ticket.status == f.status)
    elif f.open_only:
        query = query.where(
            Ticket.status.in_(("submitted", "with_team", "in_progress", "waiting_on_customer"))
        )
    if f.department_id:
        query = query.where(Ticket.department_id == f.department_id)
    if f.priority:
        query = query.where(Ticket.priority == f.priority)
    if f.assignee_id:
        query = query.where(Ticket.assignee_id == f.assignee_id)
    if f.unassigned:
        query = query.where(Ticket.assignee_id.is_(None))
    if f.created_from:
        query = query.where(Ticket.created_at >= f.created_from)
    if f.created_to:
        query = query.where(Ticket.created_at < f.created_to)
    if f.customer_id:
        query = query.where(Ticket.customer_id == f.customer_id)
    if f.channel:
        query = query.where(Ticket.channel == f.channel)
    if f.low_confidence:
        query = query.where(Ticket.routed_by == "model_low_confidence")
    if f.risk_band:
        score_id = (
            select(SlaTimer.latest_risk_score_id)
            .where(SlaTimer.ticket_id == Ticket.id, SlaTimer.kind == "first_response")
            .correlate(Ticket)
            .scalar_subquery()
        )
        query = query.where(
            select(SlaRisk.id).where(SlaRisk.id == score_id, SlaRisk.band == f.risk_band).exists()
        )
    if not f.global_access:
        if f.department_scope is None:
            query = query.where(false())
        else:
            query = query.where(Ticket.department_id == f.department_scope)
    if f.q:
        text = f.q.strip()
        like = f"%{text.replace('%', '').replace('_', '')}%"
        document = func.to_tsvector(
            "english", func.concat_ws(" ", Ticket.subject, Ticket.description)
        )
        query = query.where(
            or_(
                Ticket.display_id.ilike(text),
                Ticket.display_id.ilike(like),
                document.op("@@")(func.websearch_to_tsquery("english", text)),
            )
        )
    ordered_sort = f.sort in ("first_reply_due", "risk")
    if cursor is not None and not f.open_first and not ordered_sort:
        query = query.where(Ticket.number < cursor)
    if f.open_first:
        active = Ticket.status.in_(("submitted", "with_team", "in_progress", "waiting_on_customer"))
        if cursor is None:
            query = query.order_by(case((active, 0), else_=1), Ticket.number.desc())
            rows = list((await db.execute(query.limit(limit + 1))).scalars())
        elif cursor > 0:
            active_rows = list(
                (
                    await db.execute(
                        query.where(active, Ticket.number < cursor)
                        .order_by(Ticket.number.desc())
                        .limit(limit + 1)
                    )
                ).scalars()
            )
            rows = active_rows[: limit + 1]
            if len(active_rows) <= limit:
                remaining = limit + 1 - len(active_rows)
                closed_rows = list(
                    (
                        await db.execute(
                            query.where(~active).order_by(Ticket.number.desc()).limit(remaining)
                        )
                    ).scalars()
                )
                rows.extend(closed_rows)
        else:
            rows = list(
                (
                    await db.execute(
                        query.where(~active, Ticket.number < -cursor)
                        .order_by(Ticket.number.desc())
                        .limit(limit + 1)
                    )
                ).scalars()
            )
    else:
        if f.sort in ("first_reply_due", "risk"):
            due = (
                select(SlaTimer.due_at)
                .where(SlaTimer.ticket_id == Ticket.id, SlaTimer.kind == "first_response")
                .correlate(Ticket)
                .scalar_subquery()
            )
            if f.sort == "risk":
                score_id = (
                    select(SlaTimer.latest_risk_score_id)
                    .where(SlaTimer.ticket_id == Ticket.id, SlaTimer.kind == "first_response")
                    .correlate(Ticket)
                    .scalar_subquery()
                )
                probability = (
                    select(SlaRisk.probability).where(SlaRisk.id == score_id).scalar_subquery()
                )
                query = query.order_by(
                    probability.desc().nulls_last(), due.asc().nulls_last(), Ticket.number.desc()
                )
            else:
                query = query.order_by(due.asc().nulls_last(), Ticket.number.desc())
            offset = -cursor if cursor is not None and cursor < 0 else 0
            rows = list((await db.execute(query.offset(offset).limit(limit + 1))).scalars())
        else:
            query = query.order_by(Ticket.number.desc())
            rows = list((await db.execute(query.limit(limit + 1))).scalars())
    next_cursor = rows[limit - 1].number if len(rows) > limit else None
    if ordered_sort and len(rows) > limit:
        offset = -cursor if cursor is not None and cursor < 0 else 0
        next_cursor = -(offset + limit)
    if (
        f.open_first
        and next_cursor is not None
        and rows[limit - 1].status
        not in (
            "submitted",
            "with_team",
            "in_progress",
            "waiting_on_customer",
        )
    ):
        next_cursor = -next_cursor
    return rows[:limit], next_cursor


async def list_events(db: AsyncSession, ticket_id: uuid.UUID) -> list[TicketEvent]:
    query = select(TicketEvent).where(TicketEvent.ticket_id == ticket_id)
    return list((await db.execute(query.order_by(TicketEvent.at))).scalars())


async def list_timers(db: AsyncSession, ticket_id: uuid.UUID) -> list[SlaTimer]:
    query = select(SlaTimer).where(SlaTimer.ticket_id == ticket_id).order_by(SlaTimer.due_at)
    return list((await db.execute(query)).scalars())
