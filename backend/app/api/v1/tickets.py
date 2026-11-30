"""Tickets (M6).

Staff endpoints live under /tickets and need `ticket:read` / `ticket:write`. Customer
endpoints live under /portal/tickets; customers only ever see their own tickets, and
another customer's ticket (or another tenant's) is a 404.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DB, CurrentCustomer, Staff, require_permission
from app.core.config import get_settings
from app.core.errors import AppError, NotFoundError
from app.core.jobs import JobQueueUnavailable, enqueue
from app.core.storage import get_object_store
from app.core.tenancy import bind_tenant
from app.jobs.outbox import deliver_outbox
from app.models import (
    ChatMessage,
    ChatSession,
    ClosureCode,
    CsatResponse,
    Customer,
    Department,
    NotificationPreference,
    Prediction,
    SlaRisk,
    SlaTimer,
    Tenant,
    Ticket,
    User,
)
from app.schemas.tickets import (
    AssignIn,
    AttachmentOut,
    AttachmentPresignIn,
    AttachmentPresignOut,
    BulkActionIn,
    ChatTranscriptMessage,
    ClosureCodeOut,
    CommentIn,
    CommentList,
    CommentOut,
    CsatIn,
    CsatOut,
    CustomerCommentIn,
    CustomerRef,
    DownloadOut,
    EventOut,
    MergeIn,
    NotificationPreferences,
    Priority,
    Ref,
    RegisterAttachmentsIn,
    RoutingReviewIn,
    StaffTicketCreate,
    Status,
    TicketCreate,
    TicketDetail,
    TicketLinkIn,
    TicketList,
    TicketSummary,
    TicketUpdate,
    TimerOut,
    TransitionIn,
)
from app.services import sla_engine, tickets
from app.services.audit import Actor
from app.services.tickets import TRANSITIONS, FileRef, NewTicket, TicketFilters

logger = logging.getLogger("apuris.api.tickets")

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
    customer_rows = (
        await db.execute(select(Customer).where(Customer.id.in_({t.customer_id for t in rows})))
        if rows
        else None
    )
    customers = {c.id: c for c in customer_rows.scalars()} if customer_rows else {}
    timer_rows = (
        await db.execute(
            select(SlaTimer).where(
                SlaTimer.ticket_id.in_({t.id for t in rows}), SlaTimer.kind == "first_response"
            )
        )
        if rows
        else None
    )
    timers = {timer.ticket_id: timer for timer in timer_rows.scalars()} if timer_rows else {}
    risk_ids = {
        timer.latest_risk_score_id for timer in timers.values() if timer.latest_risk_score_id
    }
    risks = (
        {
            row.id: row
            for row in (await db.scalars(select(SlaRisk).where(SlaRisk.id.in_(risk_ids)))).all()
        }
        if risk_ids
        else {}
    )
    items = []
    for t in rows:
        item = TicketSummary.model_validate(t)
        if t.department_id is not None and t.department_id in departments:
            item.department = Ref(id=t.department_id, name=departments[t.department_id])
        if t.assignee_id is not None and t.assignee_id in users:
            item.assignee = Ref(id=t.assignee_id, name=users[t.assignee_id])
        customer = customers.get(t.customer_id)
        if customer:
            item.customer = CustomerRef(
                id=customer.id,
                email=customer.email,
                full_name=customer.full_name,
                tier=customer.tier,
            )
        timer = timers.get(t.id)
        if timer:
            item.first_reply_due_at = timer.due_at
            item.first_reply_breached = timer.breached
            item.first_reply_remaining_minutes = await sla_engine.remaining_business_minutes(
                db, t, timer
            )
            risk = risks.get(timer.latest_risk_score_id) if timer.latest_risk_score_id else None
            if risk:
                item.sla_risk_probability = risk.probability
                item.sla_risk_band = risk.band
                item.sla_risk_drivers = risk.drivers
        items.append(item)
    return items


async def _timer_outputs(db: AsyncSession, ticket_id: uuid.UUID) -> list[TimerOut]:
    timers = await tickets.list_timers(db, ticket_id)
    ticket = await tickets.get(db, ticket_id)
    risk_ids = {timer.latest_risk_score_id for timer in timers if timer.latest_risk_score_id}
    risks = (
        {
            row.id: row
            for row in (await db.scalars(select(SlaRisk).where(SlaRisk.id.in_(risk_ids)))).all()
        }
        if risk_ids
        else {}
    )
    outputs = []
    for timer in timers:
        risk = risks.get(timer.latest_risk_score_id) if timer.latest_risk_score_id else None
        outputs.append(
            TimerOut(
                kind=timer.kind,
                due_at=timer.due_at,
                met_at=timer.met_at,
                breached=timer.breached,
                remaining_minutes=await sla_engine.remaining_business_minutes(db, ticket, timer),
                risk_probability=risk.probability if risk else None,
                risk_band=risk.band if risk else None,
                risk_drivers=risk.drivers if risk else [],
            )
        )
    return outputs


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
    csat = (
        await db.execute(select(CsatResponse).where(CsatResponse.ticket_id == ticket.id))
    ).scalar_one_or_none()
    routing_prediction = (
        await db.execute(
            select(Prediction)
            .where(Prediction.ticket_id == ticket.id, Prediction.task == "department")
            .order_by(Prediction.at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    predicted_department_id = None
    if routing_prediction and staff:
        with contextlib.suppress(ValueError):
            predicted_department_id = uuid.UUID(routing_prediction.label)
    if not staff and summary.assignee is not None:
        summary.assignee.name = summary.assignee.name.split(" ", 1)[0]
    if not staff:
        summary.routing_confidence = None
    transcript: list[ChatTranscriptMessage] = []
    session_id = ticket.source_payload.get("chat_session_id")
    if not staff and session_id:
        try:
            chat_session_id = uuid.UUID(str(session_id))
        except ValueError:
            chat_session_id = None
        if chat_session_id:
            session = await db.get(ChatSession, chat_session_id)
            if session and session.customer_id == ticket.customer_id:
                messages = await db.scalars(
                    select(ChatMessage)
                    .where(ChatMessage.session_id == session.id)
                    .order_by(ChatMessage.sequence)
                )
                transcript = [
                    ChatTranscriptMessage(
                        sender=message.sender,
                        content=message.content_redacted,
                        at=message.at,
                    )
                    for message in messages
                ]
    events = await tickets.list_events(db, ticket.id)
    if not staff:
        # Customers see the ticket's progress, not who routed it where internally.
        events = [
            e
            for e in events
            if e.type in ("created", "status") or (e.type == "comment" and e.to_value == "public")
        ]
    return TicketDetail(
        **summary.model_dump(),
        description=ticket.description,
        issue_node_id=ticket.issue_node_id,
        issue_path=ticket.source_payload.get("issue_path") or [],
        steps_tried=ticket.source_payload.get("steps_tried") or [],
        routing_explanation=(
            routing_prediction.explanation if routing_prediction and staff else {}
        ),
        predicted_department_id=predicted_department_id,
        source_payload=ticket.source_payload if staff else {},
        first_responded_at=ticket.first_responded_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        comments=await _comments(db, ticket.id, staff),
        attachments=[
            AttachmentOut.model_validate(a)
            for a in await tickets.list_attachments(db, ticket.id, staff)
        ],
        events=[EventOut.model_validate(e) for e in events],
        sla_timers=await _timer_outputs(db, ticket.id),
        allowed_transitions=_allowed(ticket, "user" if staff else "customer"),
        csat_response=CsatOut.model_validate(csat) if csat else None,
        chat_transcript=transcript,
        closure_code=(
            Ref(id=closure.id, name=closure.name)
            if ticket.closure_code_id
            and (closure := await db.get(ClosureCode, ticket.closure_code_id))
            else None
        ),
        resolution_note=ticket.resolution_note,
    )


async def _staff_ticket(db: AsyncSession, ticket_id: uuid.UUID, staff: Staff) -> Ticket:
    ticket = await tickets.get(db, ticket_id)
    tickets.ensure_staff_scope(
        ticket,
        department_id=staff.user.department_id,
        global_access=staff.sees_all_departments,
    )
    return ticket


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
    staff: Read,
    status_filter: Status | None = Query(default=None, alias="status"),
    department_id: uuid.UUID | None = None,
    priority: Priority | None = None,
    assignee_id: uuid.UUID | None = None,
    unassigned: bool = False,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    q: str | None = Query(default=None, max_length=200, description="Ticket ID or text"),
    channel: str | None = Query(default=None, pattern="^(portal|email|chat|api)$"),
    low_confidence: bool = False,
    risk_band: str | None = Query(default=None, pattern="^(low|medium|high)$"),
    open_only: bool = True,
    sort: str = Query(default="risk", pattern="^(risk|first_reply_due|created)$"),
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
        channel=channel,
        low_confidence=low_confidence,
        risk_band=risk_band,
        department_scope=staff.user.department_id,
        global_access=staff.sees_all_departments,
        open_only=open_only,
        sort=sort,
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
        db,
        tenant,
        customer,
        _new_ticket(body, body.channel, body.priority),
        staff.actor,
    )
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    await _send_emails(tenant.id)
    return out


@router.get(
    "/tickets/closure-codes", response_model=list[ClosureCodeOut], summary="Active closure codes"
)
async def list_closure_codes(db: DB, _: Read) -> list[ClosureCodeOut]:
    rows = await db.scalars(
        select(ClosureCode).where(ClosureCode.is_active.is_(True)).order_by(ClosureCode.name)
    )
    return [ClosureCodeOut.model_validate(row) for row in rows]


@router.post(
    "/tickets/bulk", response_model=list[TicketSummary], summary="Apply an action to tickets"
)
async def bulk_tickets(body: BulkActionIn, db: DB, staff: Write) -> list[TicketSummary]:
    changed: list[Ticket] = []
    for ticket_id in body.ticket_ids:
        ticket = await _staff_ticket(db, ticket_id, staff)
        if body.action == "assign":
            assignee = uuid.UUID(body.value) if body.value else None
            await tickets.assign(db, ticket, assignee, staff.actor)
        elif body.action == "status":
            if body.value not in (
                "submitted",
                "with_team",
                "in_progress",
                "waiting_on_customer",
                "resolved",
                "closed",
            ):
                raise AppError("Pick a valid status.", code="invalid_bulk_action")
            await tickets.transition(
                db,
                ticket,
                body.value,
                staff.actor,
                body.reason,
                closure_code_id=body.closure_code_id,
                resolution_note=body.resolution_note,
            )
        elif body.action == "priority":
            if body.value not in ("P1", "P2", "P3", "P4"):
                raise AppError("Pick a valid priority.", code="invalid_bulk_action")
            await tickets.set_priority(db, ticket, body.value, staff.actor)
        elif body.action == "department":
            if not body.value or not body.reason:
                raise AppError("Department moves require a reason.", code="reroute_reason_required")
            await tickets.set_department(
                db, ticket, uuid.UUID(body.value), staff.actor, reason=body.reason
            )
        changed.append(ticket)
    out = await _summaries(db, changed)
    await db.commit()
    return out


@router.get("/tickets/{ticket_id}", response_model=TicketDetail, summary="One ticket")
async def get_ticket(ticket_id: uuid.UUID, db: DB, _: Read) -> TicketDetail:
    return await _detail(db, await _staff_ticket(db, ticket_id, _), staff=True)


@router.post(
    "/tickets/{ticket_id}/transition",
    response_model=TicketDetail,
    summary="Change status",
)
async def transition_ticket(
    ticket_id: uuid.UUID, body: TransitionIn, db: DB, staff: Write
) -> TicketDetail:
    ticket = await tickets.transition(
        db,
        await _staff_ticket(db, ticket_id, staff),
        body.to,
        staff.actor,
        body.reason,
        closure_code_id=body.closure_code_id,
        resolution_note=body.resolution_note,
    )
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    await _send_emails(staff.tenant.id)
    return out


@router.post("/tickets/{ticket_id}/assign", response_model=TicketDetail, summary="Assign")
async def assign_ticket(ticket_id: uuid.UUID, body: AssignIn, db: DB, staff: Write) -> TicketDetail:
    ticket = await tickets.assign(
        db, await _staff_ticket(db, ticket_id, staff), body.assignee_id, staff.actor
    )
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    await _send_emails(staff.tenant.id)
    return out


@router.patch(
    "/tickets/{ticket_id}",
    response_model=TicketDetail,
    summary="Change department or priority",
)
async def update_ticket(
    ticket_id: uuid.UUID, body: TicketUpdate, db: DB, staff: Write
) -> TicketDetail:
    if body.department_id is None and body.priority is None:
        raise AppError("Nothing to change.", code="empty_update")
    ticket = await _staff_ticket(db, ticket_id, staff)
    if body.department_id is not None:
        if ticket.department_id != body.department_id and not body.reason:
            raise AppError(
                "Give a reason for rerouting this ticket.", code="reroute_reason_required"
            )
        await tickets.set_department(
            db, ticket, body.department_id, staff.actor, reason=body.reason
        )
    if body.priority is not None:
        await tickets.set_priority(db, ticket, body.priority, staff.actor)
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    return out


@router.get(
    "/tickets/{ticket_id}/comments",
    response_model=CommentList,
    summary="Conversation and notes",
)
async def list_ticket_comments(ticket_id: uuid.UUID, db: DB, _: Read) -> CommentList:
    ticket = await _staff_ticket(db, ticket_id, _)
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
    ticket = await _staff_ticket(db, ticket_id, staff)
    if body.expected_revision is not None and body.expected_revision != ticket.revision:
        raise AppError(
            "This ticket changed while you were writing. Review the latest reply before sending.",
            code="ticket_changed",
            status_code=409,
            details={
                "expected_revision": body.expected_revision,
                "current_revision": ticket.revision,
            },
        )
    comment = await tickets.add_comment(
        db,
        ticket,
        body.body_md,
        staff.actor,
        body.is_internal,
        _files(body.attachments),
    )
    out = CommentOut.model_validate(comment)
    out.author_name = staff.user.full_name
    await db.commit()
    await _send_emails(staff.tenant.id)
    return out


@router.post("/tickets/{ticket_id}/routing-review", response_model=TicketDetail)
async def review_routing(
    ticket_id: uuid.UUID, body: RoutingReviewIn, db: DB, staff: Write
) -> TicketDetail:
    ticket = await _staff_ticket(db, ticket_id, staff)
    if body.accept:
        await tickets.accept_routing(db, ticket, staff.actor)
    else:
        if body.department_id is None or not body.reason:
            raise AppError("Pick a department and give a reason.", code="reroute_reason_required")
        await tickets.set_department(
            db,
            ticket,
            body.department_id,
            staff.actor,
            reason=body.reason,
            source="triage_assign" if ticket.routed_by == "model_low_confidence" else "reroute",
        )
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    return out


@router.post("/tickets/{ticket_id}/links", response_model=TicketDetail)
async def link_ticket(
    ticket_id: uuid.UUID, body: TicketLinkIn, db: DB, staff: Write
) -> TicketDetail:
    ticket = await _staff_ticket(db, ticket_id, staff)
    linked = await _staff_ticket(db, body.linked_ticket_id, staff)
    await tickets.link_ticket(db, ticket, linked, body.type, staff.actor)
    out = await _detail(db, ticket, staff=True)
    await db.commit()
    return out


@router.post("/tickets/{ticket_id}/merge", response_model=TicketDetail)
async def merge_ticket(ticket_id: uuid.UUID, body: MergeIn, db: DB, staff: Write) -> TicketDetail:
    target = await _staff_ticket(db, ticket_id, staff)
    duplicate = await _staff_ticket(db, body.duplicate_ticket_id, staff)
    await tickets.merge_duplicate(db, target, duplicate, staff.actor)
    out = await _detail(db, target, staff=True)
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
    ticket = await _staff_ticket(db, ticket_id, staff)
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
    ticket = await _staff_ticket(db, ticket_id, _)
    attachment = await tickets.get_attachment(db, ticket, attachment_id, include_internal=True)
    return _download(attachment.file_key, attachment.original_name)


# --- Customers ------------------------------------------------------------------------


def _customer_actor(me: CurrentCustomer) -> Actor:
    return Actor("customer", me.customer.id)


async def _save_csat(
    db: AsyncSession,
    ticket: Ticket,
    customer_id: uuid.UUID,
    body: CsatIn,
    channel: str,
) -> CsatResponse:
    if ticket.status != "resolved" or ticket.resolved_at is None:
        raise AppError(
            "You can rate this request after it is resolved.",
            code="ticket_not_resolved",
        )
    if tickets.now() - ticket.resolved_at > timedelta(days=7):
        raise AppError(
            "Ratings are available for 7 days after resolution.",
            code="csat_window_passed",
        )
    row = (
        await db.execute(select(CsatResponse).where(CsatResponse.ticket_id == ticket.id))
    ).scalar_one_or_none()
    if row is not None:
        if tickets.now() - row.created_at > timedelta(days=7):
            raise AppError("This rating can no longer be edited.", code="csat_window_passed")
        row.score = body.score
        row.comment = body.comment.strip() if body.comment else None
        row.channel = channel
        row.at = tickets.now()
    else:
        row = CsatResponse(
            tenant_id=ticket.tenant_id,
            ticket_id=ticket.id,
            customer_id=customer_id,
            score=body.score,
            comment=body.comment.strip() if body.comment else None,
            channel=channel,
            at=tickets.now(),
        )
        db.add(row)
    await db.flush()
    return row


@portal_router.get("/notification-preferences", response_model=NotificationPreferences)
async def get_notification_preferences(db: DB, me: CurrentCustomer) -> NotificationPreferences:
    row = (
        await db.execute(
            select(NotificationPreference).where(
                NotificationPreference.customer_id == me.customer.id
            )
        )
    ).scalar_one_or_none()
    return NotificationPreferences.model_validate(row) if row else NotificationPreferences()


@portal_router.put("/notification-preferences", response_model=NotificationPreferences)
async def update_notification_preferences(
    body: NotificationPreferences, db: DB, me: CurrentCustomer
) -> NotificationPreferences:
    row = (
        await db.execute(
            select(NotificationPreference).where(
                NotificationPreference.customer_id == me.customer.id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = NotificationPreference(tenant_id=me.tenant.id, customer_id=me.customer.id)
        db.add(row)
    row.ticket_updates = body.ticket_updates
    row.csat_requests = body.csat_requests
    await db.commit()
    return NotificationPreferences.model_validate(row)


@portal_router.post("/csat/{token}", response_model=CsatOut)
async def submit_email_csat(token: str, body: CsatIn, db: DB) -> CsatOut:
    try:
        claims = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["tid", "ticket", "customer", "purpose", "exp"]},
        )
        if claims.get("purpose") != "ticket_csat":
            raise ValueError("wrong token purpose")
        tenant_id = uuid.UUID(claims["tid"])
        ticket_id = uuid.UUID(claims["ticket"])
        customer_id = uuid.UUID(claims["customer"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise AppError(
            "This rating link has expired or is invalid.", code="invalid_csat_link"
        ) from exc
    await bind_tenant(db, tenant_id)
    ticket = await tickets.get_for_customer(db, ticket_id, customer_id)
    row = await _save_csat(db, ticket, customer_id, body, "email")
    await db.commit()
    return CsatOut.model_validate(row)


@portal_router.get("", response_model=TicketList, summary="My tickets")
async def list_my_tickets(
    db: DB,
    me: CurrentCustomer,
    cursor: int | None = None,
    limit: int = Query(default=25, ge=1, le=100),
) -> TicketList:
    filters = TicketFilters(customer_id=me.customer.id, open_first=True)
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


@portal_router.get("/{ticket_id}/events", summary="Stream customer-safe ticket updates")
async def stream_my_ticket_events(
    ticket_id: uuid.UUID, db: DB, me: CurrentCustomer
) -> StreamingResponse:
    ticket = await tickets.get_for_customer(db, ticket_id, me.customer.id)

    async def events() -> AsyncIterator[str]:
        seen = ticket.updated_at
        yield "event: ready\ndata: {}\n\n"
        deadline = asyncio.get_running_loop().time() + 55
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(2)
            await db.refresh(ticket)
            if ticket.updated_at != seen:
                seen = ticket.updated_at
                yield f"event: ticket\ndata: {json.dumps({'updated_at': seen.isoformat()})}\n\n"
            else:
                yield ": keep-alive\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@portal_router.post("/{ticket_id}/csat", response_model=CsatOut)
async def submit_portal_csat(
    ticket_id: uuid.UUID, body: CsatIn, db: DB, me: CurrentCustomer
) -> CsatOut:
    ticket = await tickets.get_for_customer(db, ticket_id, me.customer.id)
    row = await _save_csat(db, ticket, me.customer.id, body, "portal")
    await db.commit()
    return CsatOut.model_validate(row)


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
    ticket = await tickets.transition(db, ticket, body.to, _customer_actor(me), body.reason)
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
