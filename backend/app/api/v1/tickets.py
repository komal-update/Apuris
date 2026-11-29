"""Tickets (M6).

Staff endpoints live under /tickets and need `ticket:read` / `ticket:write`. Customer
endpoints live under /portal/tickets; customers only ever see their own tickets, and
another customer's ticket (or another tenant's) is a 404.
"""

import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DB, CurrentCustomer, Staff, require_permission
from app.core.errors import AppError, NotFoundError
from app.core.jobs import JobQueueUnavailable, enqueue
from app.core.storage import get_object_store
from app.jobs.outbox import deliver_outbox
from app.models import Customer, Department, Tenant, Ticket, User
from app.schemas.tickets import (
    AssignIn,
    AttachmentOut,
    AttachmentPresignIn,
    AttachmentPresignOut,
    CommentIn,
    CommentList,
    CommentOut,
    CustomerCommentIn,
    CustomerRef,
    DownloadOut,
    EventOut,
    Priority,
    Ref,
    RegisterAttachmentsIn,
    StaffTicketCreate,
    Status,
    TicketCreate,
    TicketDetail,
    TicketList,
    TicketSummary,
    TicketUpdate,
    TimerOut,
    TransitionIn,
)
from app.services import tickets
from app.services.audit import Actor
from app.services.tickets import TRANSITIONS, FileRef, NewTicket, TicketFilters

logger = logging.getLogger("relay.api.tickets")

router = APIRouter(tags=["tickets"])
portal_router = APIRouter(prefix="/portal/tickets", tags=["portal-tickets"])

Read = Annotated[Staff, Depends(require_permission("ticket:read"))]
Write = Annotated[Staff, Depends(require_permission("ticket:write"))]
DOWNLOAD_EXPIRES = 5 * 60


async def _send_emails(tenant_id: uuid.UUID) -> None:
    """Call after commit. If the queue is down, the beat process sends them later."""
    try:
        await enqueue(deliver_outbox, str(tenant_id))
    except JobQueueUnavailable:
        logger.warning("outbox_enqueue_failed", extra={"tenant_id": str(tenant_id)})


async def _tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFoundError("Workspace not found.")
    return tenant


def _files(refs: list) -> list[FileRef]:  # type: ignore[type-arg]
    return [FileRef(r.file_key, r.original_name) for r in refs]


async def _names(db: AsyncSession, model: type, ids: set) -> dict:  # type: ignore[type-arg]
    ids = {i for i in ids if i}
    if not ids:
        return {}
    name = model.full_name if model is User else model.name  # type: ignore[attr-defined]
    rows = await db.execute(select(model.id, name).where(model.id.in_(ids)))  # type: ignore[attr-defined]
    return {row[0]: row[1] for row in rows}


async def _summaries(db: AsyncSession, rows: list[Ticket]) -> list[TicketSummary]:
    departments = await _names(db, Department, {t.department_id for t in rows})
    users = await _names(db, User, {t.assignee_id for t in rows})
    items = []
    for t in rows:
        item = TicketSummary.model_validate(t)
        if t.department_id in departments:
            item.department = Ref(id=t.department_id, name=departments[t.department_id])
        if t.assignee_id in users:
            item.assignee = Ref(id=t.assignee_id, name=users[t.assignee_id])
        items.append(item)
    return items


def _allowed(ticket: Ticket, actor_type: str) -> list[Status]:
    moves = [
        to for (frm, to), who in TRANSITIONS.items() if frm == ticket.status and actor_type in who
    ]
    resolved_at = ticket.resolved_at if ticket.status == "resolved" else None
    if resolved_at and tickets.now() - resolved_at > tickets.REOPEN_WINDOW:
        moves = [m for m in moves if m != "in_progress"]
    return moves  # type: ignore[return-value]


async def _comments(
    db: AsyncSession, ticket_id: uuid.UUID, include_internal: bool
) -> list[CommentOut]:
    rows = await tickets.list_comments(db, ticket_id, include_internal)
    users = await _names(db, User, {c.author_id for c in rows if c.author_type == "user"})
    out = []
    for c in rows:
        comment = CommentOut.model_validate(c)
        comment.author_name = users.get(c.author_id) if c.author_type == "user" else None
        out.append(comment)
    return out


async def _detail(db: AsyncSession, ticket: Ticket, staff: bool) -> TicketDetail:
    summary = (await _summaries(db, [ticket]))[0]
    customer = await db.get(Customer, ticket.customer_id)
    events = await tickets.list_events(db, ticket.id)
    if not staff:
        # Customers see the ticket's progress, not who routed it where internally.
        events = [e for e in events if e.type in ("created", "status")]
    return TicketDetail(
        **summary.model_dump(),
        description=ticket.description,
        issue_node_id=ticket.issue_node_id,
        issue_path=ticket.source_payload.get("issue_path") or [],
        steps_tried=ticket.source_payload.get("steps_tried") or [],
        routed_by=ticket.routed_by,
        routing_confidence=ticket.routing_confidence if staff else None,
        source_payload=ticket.source_payload if staff else {},
        customer=(
            CustomerRef(id=customer.id, email=customer.email, full_name=customer.full_name)
            if customer and staff
            else None
        ),
        first_responded_at=ticket.first_responded_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        comments=await _comments(db, ticket.id, staff),
        attachments=[
            AttachmentOut.model_validate(a)
            for a in await tickets.list_attachments(db, ticket.id, staff)
        ],
        events=[EventOut.model_validate(e) for e in events],
        sla_timers=[TimerOut.model_validate(t) for t in await tickets.list_timers(db, ticket.id)],
        allowed_transitions=_allowed(ticket, "user" if staff else "customer"),
    )


def _new_ticket(body: TicketCreate, channel: str, priority: str | None = None) -> NewTicket:
    return NewTicket(
        subject=body.subject,
        description=body.description,
        issue_node_id=body.issue_node_id,
        priority=priority,
        channel=channel,
        steps_tried=body.steps_tried,
        chat_session_id=body.chat_session_id,
        transcript_ref=body.transcript_ref,
        confirmed_summary=body.confirmed_summary,
        attachments=_files(body.attachments),
    )


def _presign(tenant_id: uuid.UUID, body: AttachmentPresignIn) -> AttachmentPresignOut:
    key, post, expires = tickets.presign_attachment(tenant_id, body.filename, body.size_bytes)
    return AttachmentPresignOut(file_key=key, url=post.url, fields=post.fields, expires_in=expires)


def _download(file_key: str, name: str) -> DownloadOut:
    url = get_object_store().presign_get(file_key, name, DOWNLOAD_EXPIRES)
    return DownloadOut(url=url, expires_in=DOWNLOAD_EXPIRES)


# --- Staff ----------------------------------------------------------------------------


@router.get("/tickets", response_model=TicketList, summary="Tickets, newest first")
async def list_tickets(
    db: DB,
    _: Read,
    status_filter: Status | None = Query(default=None, alias="status"),
    department_id: uuid.UUID | None = None,
    priority: Priority | None = None,
    assignee_id: uuid.UUID | None = None,
    unassigned: bool = False,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    q: str | None = Query(default=None, max_length=200, description="Ticket ID or text"),
    cursor: int | None = None,
    limit: int = Query(default=25, ge=1, le=100),
) -> TicketList:
    filters = TicketFilters(
        status=status_filter,
        department_id=department_id,
        priority=priority,
        assignee_id=assignee_id,
        unassigned=unassigned,
        created_from=created_from,
        created_to=created_to,
        q=q,
    )
    rows, next_cursor = await tickets.list_tickets(db, filters, cursor, limit)
    return TicketList(items=await _summaries(db, rows), next_cursor=next_cursor)


@router.post(
    "/tickets",
    response_model=TicketDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Raise a ticket for a customer",
)
async def create_ticket(body: StaffTicketCreate, db: DB, staff: Write) -> TicketDetail:
    tenant = await _tenant(db, staff.tenant.id)
    email = body.customer_email.lower()
    customer = (
        await db.execute(select(Customer).where(Customer.email == email))
    ).scalar_one_or_none()
    if customer is None:
        customer = Customer(tenant_id=tenant.id, email=email, full_name=body.customer_name)
        db.add(customer)
        await db.flush()
    ticket = await tickets.create(
        db, tenant, customer, _new_ticket(body, body.channel, body.priority), staff.actor
    )
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    await _send_emails(tenant.id)
    return out


@router.get("/tickets/{ticket_id}", response_model=TicketDetail, summary="One ticket")
async def get_ticket(ticket_id: uuid.UUID, db: DB, _: Read) -> TicketDetail:
    return await _detail(db, await tickets.get(db, ticket_id), staff=True)


@router.post(
    "/tickets/{ticket_id}/transition", response_model=TicketDetail, summary="Change status"
)
async def transition_ticket(
    ticket_id: uuid.UUID, body: TransitionIn, db: DB, staff: Write
) -> TicketDetail:
    ticket = await tickets.transition(db, await tickets.get(db, ticket_id), body.to, staff.actor)
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    await _send_emails(staff.tenant.id)
    return out


@router.post("/tickets/{ticket_id}/assign", response_model=TicketDetail, summary="Assign")
async def assign_ticket(ticket_id: uuid.UUID, body: AssignIn, db: DB, staff: Write) -> TicketDetail:
    ticket = await tickets.assign(
        db, await tickets.get(db, ticket_id), body.assignee_id, staff.actor
    )
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    return out


@router.patch(
    "/tickets/{ticket_id}", response_model=TicketDetail, summary="Change department or priority"
)
async def update_ticket(
    ticket_id: uuid.UUID, body: TicketUpdate, db: DB, staff: Write
) -> TicketDetail:
    if body.department_id is None and body.priority is None:
        raise AppError("Nothing to change.", code="empty_update")
    ticket = await tickets.get(db, ticket_id)
    if body.department_id is not None:
        await tickets.set_department(db, ticket, body.department_id, staff.actor)
    if body.priority is not None:
        await tickets.set_priority(db, ticket, body.priority, staff.actor)
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    return out


@router.get(
    "/tickets/{ticket_id}/comments", response_model=CommentList, summary="Conversation and notes"
)
async def list_ticket_comments(ticket_id: uuid.UUID, db: DB, _: Read) -> CommentList:
    ticket = await tickets.get(db, ticket_id)
    return CommentList(items=await _comments(db, ticket.id, include_internal=True))


@router.post(
    "/tickets/{ticket_id}/comments",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Reply to the customer, or add an internal note",
)
async def create_ticket_comment(
    ticket_id: uuid.UUID, body: CommentIn, db: DB, staff: Write
) -> CommentOut:
    ticket = await tickets.get(db, ticket_id)
    comment = await tickets.add_comment(
        db, ticket, body.body_md, staff.actor, body.is_internal, _files(body.attachments)
    )
    out = CommentOut.model_validate(comment)
    out.author_name = staff.user.full_name
    await db.commit()
    await _send_emails(staff.tenant.id)
    return out


@router.post(
    "/tickets/attachments/presign",
    response_model=AttachmentPresignOut,
    summary="Get an upload URL for a ticket attachment",
)
async def presign_ticket_attachment(
    body: AttachmentPresignIn, staff: Write
) -> AttachmentPresignOut:
    return _presign(staff.tenant.id, body)


@router.post(
    "/tickets/{ticket_id}/attachments",
    response_model=list[AttachmentOut],
    status_code=status.HTTP_201_CREATED,
    summary="Attach uploaded files to a ticket",
)
async def register_ticket_attachments(
    ticket_id: uuid.UUID, body: RegisterAttachmentsIn, db: DB, staff: Write
) -> list[AttachmentOut]:
    ticket = await tickets.get(db, ticket_id)
    added = await tickets.attach(db, ticket, _files(body.attachments), staff.actor)
    out = [AttachmentOut.model_validate(a) for a in added]
    await db.commit()
    return out


@router.get(
    "/tickets/{ticket_id}/attachments/{attachment_id}/download",
    response_model=DownloadOut,
    summary="A short-lived download URL",
)
async def download_ticket_attachment(
    ticket_id: uuid.UUID, attachment_id: uuid.UUID, db: DB, _: Read
) -> DownloadOut:
    ticket = await tickets.get(db, ticket_id)
    attachment = await tickets.get_attachment(db, ticket, attachment_id, include_internal=True)
    return _download(attachment.file_key, attachment.original_name)


# --- Customers ------------------------------------------------------------------------


def _customer_actor(me: CurrentCustomer) -> Actor:
    return Actor("customer", me.customer.id)


@portal_router.get("", response_model=TicketList, summary="My tickets")
async def list_my_tickets(
    db: DB,
    me: CurrentCustomer,
    cursor: int | None = None,
    limit: int = Query(default=25, ge=1, le=100),
) -> TicketList:
    filters = TicketFilters(customer_id=me.customer.id)
    rows, next_cursor = await tickets.list_tickets(db, filters, cursor, limit)
    items = await _summaries(db, rows)
    for item in items:
        item.assignee = None
    return TicketList(items=items, next_cursor=next_cursor)


@portal_router.post(
    "",
    response_model=TicketDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Raise a ticket",
)
async def create_my_ticket(body: TicketCreate, db: DB, me: CurrentCustomer) -> TicketDetail:
    tenant = await _tenant(db, me.tenant.id)
    ticket = await tickets.create(
        db, tenant, me.customer, _new_ticket(body, "portal"), _customer_actor(me)
    )
    out = await _detail(db, ticket, staff=False)
    await db.commit()
    await _send_emails(tenant.id)
    return out


@portal_router.get("/{ticket_id}", response_model=TicketDetail, summary="One of my tickets")
async def get_my_ticket(ticket_id: uuid.UUID, db: DB, me: CurrentCustomer) -> TicketDetail:
    ticket = await tickets.get_for_customer(db, ticket_id, me.customer.id)
    return await _detail(db, ticket, staff=False)


@portal_router.post(
    "/{ticket_id}/comments",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Reply on my ticket",
)
async def create_my_ticket_comment(
    ticket_id: uuid.UUID, body: CustomerCommentIn, db: DB, me: CurrentCustomer
) -> CommentOut:
    ticket = await tickets.get_for_customer(db, ticket_id, me.customer.id)
    comment = await tickets.add_comment(
        db, ticket, body.body_md, _customer_actor(me), files=_files(body.attachments)
    )
    out = CommentOut.model_validate(comment)
    await db.commit()
    await _send_emails(me.tenant.id)
    return out


@portal_router.post(
    "/{ticket_id}/transition",
    response_model=TicketDetail,
    summary="Reopen (to in_progress) or close my resolved ticket",
)
async def transition_my_ticket(
    ticket_id: uuid.UUID, body: TransitionIn, db: DB, me: CurrentCustomer
) -> TicketDetail:
    ticket = await tickets.get_for_customer(db, ticket_id, me.customer.id)
    ticket = await tickets.transition(db, ticket, body.to, _customer_actor(me))
    out = await _detail(db, ticket, staff=False)
    await db.commit()
    await _send_emails(me.tenant.id)
    return out


@portal_router.post(
    "/attachments/presign",
    response_model=AttachmentPresignOut,
    summary="Get an upload URL for an attachment",
)
async def presign_my_attachment(
    body: AttachmentPresignIn, me: CurrentCustomer
) -> AttachmentPresignOut:
    return _presign(me.tenant.id, body)


@portal_router.get(
    "/{ticket_id}/attachments/{attachment_id}/download",
    response_model=DownloadOut,
    summary="A short-lived download URL for one of my attachments",
)
async def download_my_attachment(
    ticket_id: uuid.UUID, attachment_id: uuid.UUID, db: DB, me: CurrentCustomer
) -> DownloadOut:
    ticket = await tickets.get_for_customer(db, ticket_id, me.customer.id)
    attachment = await tickets.get_attachment(db, ticket, attachment_id, include_internal=False)
    return _download(attachment.file_key, attachment.original_name)
