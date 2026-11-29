"""Customer and widget chat APIs with resumable server-sent events."""

import asyncio
import json
import secrets
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse
from relay_ml.text import redact
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.deps import (
    DB,
    Client,
    CurrentStaff,
    PortalCustomer,
    Staff,
    _bearer,
    current_customer,
)
from app.api.v1.portal import _response
from app.api.v1.tickets import _send_emails
from app.core import ratelimit
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.email import send_email
from app.core.errors import AppError, ConflictError, ForbiddenError, UnauthorizedError
from app.core.redis import get_redis
from app.core.storage import get_object_store
from app.models import ChatMessage, ChatSession, ChatSettings, Customer, Department
from app.schemas.auth import AcceptedResponse, CustomerAuthResponse
from app.schemas.chat import (
    ChatAction,
    ChatButton,
    ChatCode,
    ChatDraftOut,
    ChatEmail,
    ChatIdentity,
    ChatLine,
    ChatOut,
    ChatTicketOut,
    DraftEdit,
    DraftFile,
    DraftUpload,
    StartChat,
    WidgetSettingsIn,
    WidgetSettingsOut,
)
from app.schemas.tickets import AttachmentPresignOut
from app.services import auth, chat, chat_safety, help_centre, tickets, widget
from app.services.tenants import PublicTenant

router = APIRouter(prefix="/portal/tenants/{slug}/chat", tags=["chat"])
console_router = APIRouter(prefix="/chat/widget", tags=["chat-settings"])
Resume = Annotated[str | None, Header(alias="X-Chat-Resume", max_length=100)]


class Context:
    def __init__(self, tenant: PublicTenant, me: PortalCustomer | None, request: Request):
        self.tenant = tenant
        self.customer = me.customer if me else None
        self.key = request.headers.get("x-widget-key")
        self.parent = request.headers.get("x-widget-origin")
        self.request = request
        self.is_widget = self.key is not None


async def context(slug: str, db: DB, request: Request) -> Context:
    credentials = await _bearer(request)
    me = await current_customer(db, credentials) if credentials else None
    if me and me.tenant.slug != slug:
        raise ForbiddenError("This customer belongs to another workspace.")
    tenant = me.tenant if me else await help_centre.bind_public_tenant(db, slug)
    ctx = Context(tenant, me, request)
    if ctx.is_widget:
        if not ctx.parent:
            raise ForbiddenError("This widget is unavailable on this site.")
        widget.authorize(await chat.settings(db), ctx.key, ctx.parent)
    return ctx


Ctx = Annotated[Context, Depends(context)]


async def snapshot(db: DB, item: ChatSession, token: str | None = None) -> ChatOut:
    lines = (
        await db.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == item.id)
            .order_by(ChatMessage.sequence)
        )
    ).all()
    customer = await db.get(Customer, item.customer_id) if item.customer_id else None
    result = ChatOut(
        id=item.id,
        state=item.state,
        revision=item.revision,
        outcome=item.outcome,
        resume=token,
        email=customer.email if customer else None,
        messages=[
            ChatLine(
                sequence=m.sequence,
                sender=m.sender,
                content=m.content_redacted,
                sources=m.meta.get("sources", []),
                step=m.meta.get("step"),
            )
            for m in lines
        ],
        buttons=[ChatButton(**button) for button in item.context.get("buttons", [])],
        path=item.context.get("path", []),
    )
    if item.state == "DRAFT":
        draft = await chat.draft_for(db, item)
        team = (
            await db.get(Department, draft.predicted_department_id)
            if draft.predicted_department_id
            else None
        )
        priority = chat.priority(draft)
        result.draft = ChatDraftOut(
            summary=draft.user_summary,
            steps_tried=draft.steps_tried,
            team=team.name if team else None,
            priority=priority,
            confidence=draft.confidence,
            terms=draft.explanation.get("terms", []),
            reply_minutes=await chat.first_reply(db, priority),
            blocking=draft.blocking,
            consent=draft.consent,
            attachments=[ref["original_name"] for ref in draft.attachments],
        )
    if item.ticket_id:
        ticket = await tickets.get(db, item.ticket_id)
        department = (
            await db.get(Department, ticket.department_id) if ticket.department_id else None
        )
        timer = next(
            (t for t in await tickets.list_timers(db, ticket.id) if t.kind == "first_response"),
            None,
        )
        result.ticket = ChatTicketOut(
            id=ticket.id,
            display_id=ticket.display_id,
            team=department.name if department else None,
            first_reply_due=timer.due_at if timer else None,
        )
    return result


async def access(
    db: DB,
    ctx: Context,
    session_id: uuid.UUID,
    resume: str | None,
    *,
    lock: bool = False,
) -> ChatSession:
    item = await chat.get(db, session_id, ctx.customer, resume, lock=lock, widget=ctx.is_widget)
    if item.channel == "widget" and (
        not ctx.is_widget or item.context.get("widget_origin") != ctx.parent
    ):
        raise ForbiddenError("This chat is unavailable on this site.")
    if lock and await chat.expire(db, item):
        await db.commit()
    return item


async def mutable(
    db: DB, ctx: Context, session_id: uuid.UUID, resume: str | None, client: Client
) -> ChatSession:
    await ratelimit.hit(f"chat:ip:{client.ip}", 90, 60)
    await ratelimit.hit(f"chat:session:{ctx.tenant.id}:{session_id}", 30, 60)
    return await access(db, ctx, session_id, resume, lock=True)


def require_draft(item: ChatSession) -> None:
    if item.state != "DRAFT":
        raise ConflictError("This chat has no open draft.")


def require_revision(item: ChatSession, revision: int) -> None:
    if item.revision != revision:
        raise ConflictError("The chat changed. Reload the latest reply and try again.")


@router.post("/sessions", response_model=ChatOut, status_code=201)
async def start(body: StartChat, db: DB, ctx: Ctx, client: Client) -> ChatOut:
    await ratelimit.hit(f"chat:start:{client.ip}", 20, 60)
    if ctx.is_widget != (body.channel == "widget") or (body.identity and not ctx.is_widget):
        raise ForbiddenError("Invalid chat channel.")
    customer = ctx.customer
    if body.identity and ctx.parent:
        config = widget.authorize(await chat.settings(db), ctx.key, ctx.parent)
        customer = await widget.identity(db, ctx.tenant, config, body.identity, ctx.parent)
    item, token = await chat.start(
        db,
        ctx.tenant.id,
        customer,
        body.channel,
        body.language,
        body.issue_id,
        body.query,
    )
    if ctx.is_widget:
        chat.patch(item, widget_origin=ctx.parent)
    result = await snapshot(db, item, token)
    await db.commit()
    return result


@router.get("/sessions/{session_id}", response_model=ChatOut)
async def get(session_id: uuid.UUID, db: DB, ctx: Ctx, resume: Resume = None) -> ChatOut:
    return await snapshot(db, await access(db, ctx, session_id, resume, lock=True))


async def typing(session_id: uuid.UUID, active: bool) -> None:
    try:
        if active:
            await get_redis().set(f"chat:typing:{session_id}", "1", ex=15)
        else:
            await get_redis().delete(f"chat:typing:{session_id}")
    except Exception:
        return


@router.post("/sessions/{session_id}/messages", response_model=ChatOut)
async def act(
    session_id: uuid.UUID,
    body: ChatAction,
    db: DB,
    ctx: Ctx,
    client: Client,
    resume: Resume = None,
) -> ChatOut:
    item = await mutable(db, ctx, session_id, resume, client)
    require_revision(item, body.revision)
    await typing(session_id, True)
    try:
        if body.action in {"issue", "category"}:
            try:
                node_id = uuid.UUID(body.value or "")
            except ValueError as exc:
                raise AppError("Choose a suggested topic.", status_code=422) from exc
            await chat.select_node(db, item, body.action, node_id)
        else:
            if body.action == "text" and body.value is None:
                raise AppError("Enter a message.", status_code=422)
            await chat.act(db, item, body.action, body.value)
        result = await snapshot(db, item)
        await db.commit()
        return result
    finally:
        await typing(session_id, False)


@router.get("/sessions/{session_id}/events", response_class=StreamingResponse)
async def events(
    session_id: uuid.UUID, db: DB, ctx: Ctx, cursor: int = 0, resume: Resume = None
) -> StreamingResponse:
    await access(db, ctx, session_id, resume)
    await db.rollback()

    async def stream() -> AsyncIterator[str]:
        revision = cursor
        was_typing = False
        for _ in range(30):
            if await ctx.request.is_disconnected():
                break
            async with get_sessionmaker()() as stream_db:
                try:
                    stream_ctx = await context(ctx.tenant.slug, stream_db, ctx.request)
                    item = await access(stream_db, stream_ctx, session_id, resume)
                    if item.revision > revision:
                        result = await snapshot(stream_db, item)
                        revision = result.revision
                        event = f"id: {revision}\nevent: chat\ndata: {result.model_dump_json()}\n\n"
                    else:
                        event = ": keepalive\n\n"
                except AppError:
                    break
            try:
                is_typing = bool(await get_redis().get(f"chat:typing:{session_id}"))
            except Exception:
                is_typing = False
            if is_typing != was_typing:
                yield f"event: typing\ndata: {json.dumps(is_typing)}\n\n"
                was_typing = is_typing
            yield event
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/claim", response_model=ChatOut)
async def claim(
    session_id: uuid.UUID, db: DB, ctx: Ctx, client: Client, resume: Resume = None
) -> ChatOut:
    if ctx.customer is None:
        raise UnauthorizedError("Sign in to claim this chat.")
    item = await mutable(db, ctx, session_id, resume, client)
    require_draft(item)
    if item.customer_id is None:
        item.customer_id, item.anonymous_id = ctx.customer.id, None
        item.resume_digest = None
        item.revision += 1
        item.last_activity_at = tickets.now()
    result = await snapshot(db, item)
    await db.commit()
    return result


@router.post("/sessions/{session_id}/identity", response_model=ChatOut)
async def identify(
    session_id: uuid.UUID,
    body: ChatIdentity,
    db: DB,
    ctx: Ctx,
    client: Client,
    resume: Resume = None,
) -> ChatOut:
    item = await mutable(db, ctx, session_id, resume, client)
    if not ctx.is_widget or not ctx.parent:
        raise ForbiddenError("Widget identity requires an allowed embedding origin.")
    config = widget.authorize(await chat.settings(db), ctx.key, ctx.parent)
    customer = await widget.identity(db, ctx.tenant, config, body.identity, ctx.parent)
    if item.customer_id and customer.id != item.customer_id:
        raise ForbiddenError("This chat belongs to another customer.")
    token = None
    if item.customer_id is None:
        item.customer_id, item.anonymous_id = customer.id, None
        item.revision += 1
        token = chat.rotate_resume(item)
    result = await snapshot(db, item, token)
    await db.commit()
    return result


@router.post("/sessions/{session_id}/email/request", status_code=202)
async def request_email(
    session_id: uuid.UUID,
    body: ChatEmail,
    db: DB,
    ctx: Ctx,
    client: Client,
    tasks: BackgroundTasks,
    resume: Resume = None,
) -> AcceptedResponse:
    item = await mutable(db, ctx, session_id, resume, client)
    require_draft(item)
    if item.customer_id:
        raise ConflictError("This chat already has a verified customer.")
    email = await auth.request_customer_otp(
        db, ctx.tenant.slug, body.email.lower(), client, chat_id=item.id
    )
    if email:
        tasks.add_task(send_email, email)
    return AcceptedResponse()


@router.post("/sessions/{session_id}/email/verify")
async def verify_email(
    session_id: uuid.UUID,
    body: ChatCode,
    db: DB,
    ctx: Ctx,
    client: Client,
    response: Response,
    resume: Resume = None,
) -> ChatOut | CustomerAuthResponse:
    item = await mutable(db, ctx, session_id, resume, client)
    require_draft(item)
    if item.customer_id:
        raise ConflictError("This chat already has a verified customer.")
    customer, tenant, tokens = await auth.verify_customer_otp(
        db,
        ctx.tenant.slug,
        body.email.lower(),
        body.code,
        client,
        chat_id=item.id,
    )
    item.customer_id, item.anonymous_id = customer.id, None
    item.last_activity_at = tickets.now()
    item.revision += 1
    if ctx.is_widget:
        result = await snapshot(db, item, chat.rotate_resume(item))
        await db.commit()
        return result
    item.resume_digest = None
    await db.commit()
    return _response(response, customer, tenant, tokens)


@router.patch("/sessions/{session_id}/draft", response_model=ChatOut)
async def edit(
    session_id: uuid.UUID,
    body: DraftEdit,
    db: DB,
    ctx: Ctx,
    client: Client,
    resume: Resume = None,
) -> ChatOut:
    item = await mutable(db, ctx, session_id, resume, client)
    require_draft(item)
    require_revision(item, body.revision)
    draft = await chat.draft_for(db, item)
    summary = redact(body.summary)
    if chat_safety.injection(summary):
        raise AppError(chat_safety.REFUSAL, status_code=422)
    if draft.user_summary != summary:
        draft.user_summary = summary
        await chat.classify(db, item, draft, await chat.customer_text(db, item))
    draft.blocking, draft.consent = body.blocking, body.consent
    item.revision += 1
    item.last_activity_at = tickets.now()
    result = await snapshot(db, item)
    await db.commit()
    return result


@router.post("/sessions/{session_id}/draft/uploads/presign", response_model=AttachmentPresignOut)
async def upload(
    session_id: uuid.UUID,
    body: DraftUpload,
    db: DB,
    ctx: Ctx,
    client: Client,
    resume: Resume = None,
) -> AttachmentPresignOut:
    item = await mutable(db, ctx, session_id, resume, client)
    require_draft(item)
    if not tickets._mime_for(body.filename).startswith("image/"):
        raise AppError("Upload a screenshot image.", status_code=422)
    key, post, duration = tickets.presign_attachment(
        item.tenant_id, body.filename, body.size_bytes, scope=f"chat/{item.id}/"
    )
    files = dict(item.context.get("uploads", {}))
    if len(files) >= 10:
        raise ConflictError("This draft has reached its upload limit.")
    files[key] = redact(body.filename.replace(chr(92), "/").rsplit("/", 1)[-1])
    chat.patch(item, uploads=files)
    item.last_activity_at = tickets.now()
    await db.commit()
    return AttachmentPresignOut(file_key=key, url=post.url, fields=post.fields, expires_in=duration)


@router.post("/sessions/{session_id}/draft/uploads", response_model=ChatOut)
async def register(
    session_id: uuid.UUID,
    body: DraftFile,
    db: DB,
    ctx: Ctx,
    client: Client,
    resume: Resume = None,
) -> ChatOut:
    item = await mutable(db, ctx, session_id, resume, client)
    require_draft(item)
    draft = await chat.draft_for(db, item)
    filename = item.context.get("uploads", {}).get(body.file_key)
    if filename is None:
        raise AppError("Upload a file for this chat first.", status_code=422)
    if not any(ref["file_key"] == body.file_key for ref in draft.attachments):
        if len(draft.attachments) >= tickets.MAX_FILES:
            raise AppError("Attach up to five screenshots.", status_code=422)
        if await asyncio.to_thread(get_object_store().size, body.file_key) is None:
            raise AppError("We couldn't find the screenshot. Upload it again.", status_code=422)
        draft.attachments = [
            *draft.attachments,
            {"file_key": body.file_key, "original_name": filename},
        ]
        item.revision += 1
        item.last_activity_at = tickets.now()
    result = await snapshot(db, item)
    await db.commit()
    return result


@router.post("/sessions/{session_id}/draft/confirm", response_model=ChatOut)
async def confirm(
    session_id: uuid.UUID, db: DB, ctx: Ctx, client: Client, resume: Resume = None
) -> ChatOut:
    item = await mutable(db, ctx, session_id, resume, client)
    was_sent = item.state == "SENT"
    await chat.confirm(db, item)
    result = await snapshot(db, item)
    await db.commit()
    if not was_sent:
        await _send_emails(ctx.tenant.id)
    return result


@router.get("/widget/frame-policy")
async def frame_policy(slug: str, key: str, db: DB) -> Response:
    await help_centre.bind_public_tenant(db, slug)
    config = widget.authorize(await chat.settings(db), key, None)
    policy = "frame-ancestors " + (" ".join(config.allowed_origins) or "'none'")
    return Response(
        status_code=204,
        headers={"Content-Security-Policy": policy, "Cache-Control": "no-store"},
    )


def admin(staff: Staff) -> None:
    if not staff.can("onboarding:write"):
        raise ForbiddenError("Only workspace administrators can manage the widget.")


async def widget_settings(db: DB, staff: Staff) -> ChatSettings:
    admin(staff)
    config = await chat.settings(db)
    if config is None:
        await db.execute(
            insert(ChatSettings)
            .values(
                tenant_id=staff.tenant.id,
                widget_key=secrets.token_urlsafe(24),
            )
            .on_conflict_do_nothing(index_elements=[ChatSettings.tenant_id])
        )
        config = (await db.scalars(select(ChatSettings))).one()
    return config


def widget_output(config: ChatSettings, slug: str) -> WidgetSettingsOut:
    settings = get_settings()
    return WidgetSettingsOut(
        allowed_origins=config.allowed_origins,
        widget_key=config.widget_key,
        retain_original=config.retain_original,
        identity_public_key=config.identity_public_key,
        iframe_url=f"{settings.portal_scheme}://{slug}.{settings.portal_base_domain}",
    )


@console_router.get("/settings", response_model=WidgetSettingsOut)
async def get_settings_route(db: DB, staff: CurrentStaff) -> WidgetSettingsOut:
    result = widget_output(await widget_settings(db, staff), staff.tenant.slug)
    await db.commit()
    return result


@console_router.put("/settings", response_model=WidgetSettingsOut)
async def put_settings_route(
    body: WidgetSettingsIn, db: DB, staff: CurrentStaff
) -> WidgetSettingsOut:
    config = await widget_settings(db, staff)
    config.allowed_origins = sorted({widget.origin(item) for item in body.allowed_origins})
    if body.identity_public_key:
        widget.public_key(body.identity_public_key)
    config.identity_public_key = body.identity_public_key
    config.retain_original = body.retain_original
    result = widget_output(config, staff.tenant.slug)
    await db.commit()
    return result
