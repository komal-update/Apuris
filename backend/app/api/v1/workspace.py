"""M10 agent workspace supporting resources."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, Response, WebSocket, WebSocketDisconnect, status
from sqlalchemy import func, or_, select

from app.api.deps import DB, Staff, require_permission
from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import AppError, NotFoundError
from app.core.redis import get_redis
from app.core.tenancy import bind_tenant
from app.models import (
    AuthSession,
    DomainEvent,
    Macro,
    SavedView,
    StaffNotification,
    StaffNotificationPreference,
    User,
)
from app.schemas.tickets import CommentOut
from app.schemas.workspace import (
    LiveTokenOut,
    MacroApplyIn,
    MacroIn,
    MacroOut,
    MacroPreviewOut,
    NotificationList,
    NotificationOut,
    NotificationPreferenceIn,
    NotificationPreferenceOut,
    PresenceIn,
    PresenceOut,
    SavedViewIn,
    SavedViewOut,
)
from app.services import tickets, workspace

router = APIRouter(tags=["agent-workspace"])
Read = Annotated[Staff, Depends(require_permission("ticket:read"))]
Write = Annotated[Staff, Depends(require_permission("ticket:write"))]


@router.post("/live/token", response_model=LiveTokenOut)
async def live_token(staff: Read) -> LiveTokenOut:
    ttl = 60
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "aud": "apuris-live",
            "tid": str(staff.tenant.id),
            "uid": str(staff.user.id),
            "sid": str(staff.session_id),
            "iat": now,
            "exp": now + timedelta(seconds=ttl),
        },
        get_settings().jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    return LiveTokenOut(token=token, expires_in=ttl)


@router.websocket("/live")
async def live(websocket: WebSocket, token: str) -> None:
    try:
        payload = jwt.decode(
            token,
            get_settings().jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            audience=["apuris-live", "relay-live"],
        )
        tenant_id = uuid.UUID(payload["tid"])
        user_id = uuid.UUID(payload["uid"])
        session_id = uuid.UUID(payload["sid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        await websocket.close(code=4401)
        return
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        session = await db.get(AuthSession, session_id)
        user = await db.get(User, user_id)
        if session is None or session.revoked_at or user is None or not user.is_active:
            await websocket.close(code=4401)
            return
        user_name = user.full_name
    await websocket.accept()
    redis = get_redis()
    # Keep the Redis channel stable while old and new API instances may overlap.
    channel = f"relay:live:{tenant_id}"
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel)
    cursor = datetime.now(UTC)
    seen: set[str] = set()
    await websocket.send_json({"type": "ready", "at": cursor.isoformat()})
    try:
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive_json(), timeout=0.25)
                kind = message.get("type")
                if kind in ("viewing", "typing"):
                    await redis.publish(
                        channel,
                        json.dumps(
                            {
                                "type": kind,
                                "ticket_id": message.get("ticket_id"),
                                "active": bool(message.get("active", True)),
                                "user_id": str(user_id),
                                "user_name": user_name,
                            }
                        ),
                    )
            except TimeoutError:
                pass
            queued = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.01)
            if queued and queued.get("data"):
                data = queued["data"]
                await websocket.send_text(data if isinstance(data, str) else data.decode())
            async with get_sessionmaker()() as db:
                await bind_tenant(db, tenant_id)
                events = list(
                    (
                        await db.scalars(
                            select(DomainEvent)
                            .where(DomainEvent.created_at >= cursor)
                            .order_by(DomainEvent.created_at, DomainEvent.id)
                            .limit(100)
                        )
                    ).all()
                )
            for event in events:
                if str(event.id) in seen:
                    continue
                seen.add(str(event.id))
                cursor = max(cursor, event.created_at)
                await websocket.send_json(
                    {
                        "type": event.type,
                        "payload": event.payload,
                        "at": event.created_at.isoformat(),
                    }
                )
            if len(seen) > 500:
                seen.clear()
    except WebSocketDisconnect:
        pass
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.close()


@router.get("/saved-views", response_model=list[SavedViewOut])
async def list_views(db: DB, staff: Read) -> list[SavedViewOut]:
    rows = await db.scalars(
        select(SavedView)
        .where(or_(SavedView.user_id == staff.user.id, SavedView.user_id.is_(None)))
        .order_by(SavedView.user_id.is_(None), SavedView.name)
    )
    return [SavedViewOut.model_validate(row) for row in rows]


@router.post("/saved-views", response_model=SavedViewOut, status_code=status.HTTP_201_CREATED)
async def create_view(body: SavedViewIn, db: DB, staff: Write) -> SavedViewOut:
    if body.shared and not ({"lead", "admin", "owner"} & set(staff.roles)):
        raise AppError(
            "Only leads and admins can create shared views.",
            code="shared_view_forbidden",
            status_code=403,
        )
    user_id = None if body.shared else staff.user.id
    if body.is_default and user_id:
        await workspace.reset_default_view(db, staff.tenant.id, user_id)
    row = SavedView(
        tenant_id=staff.tenant.id,
        user_id=user_id,
        name=body.name.strip(),
        filters=body.filters,
        sort=body.sort,
        is_default=body.is_default,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return SavedViewOut.model_validate(row)


@router.delete("/saved-views/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_view(view_id: uuid.UUID, db: DB, staff: Write) -> Response:
    row = await db.get(SavedView, view_id)
    if row is None:
        raise NotFoundError("Saved view not found.")
    await workspace.delete_view(db, row, staff.user.id, staff.sees_all_departments)
    await db.commit()
    return Response(status_code=204)


@router.get("/macros", response_model=list[MacroOut])
async def list_macros(db: DB, staff: Read) -> list[MacroOut]:
    rows = await db.scalars(
        select(Macro)
        .where(or_(Macro.department_id.is_(None), Macro.department_id == staff.user.department_id))
        .order_by(Macro.title)
    )
    return [MacroOut.model_validate(row) for row in rows]


@router.post("/macros", response_model=MacroOut, status_code=status.HTTP_201_CREATED)
async def create_macro(body: MacroIn, db: DB, staff: Write) -> MacroOut:
    workspace.validate_macro(body.body_md, body.actions)
    department_id = body.department_id
    if not staff.sees_all_departments:
        department_id = staff.user.department_id
    row = Macro(
        tenant_id=staff.tenant.id,
        department_id=department_id,
        title=body.title.strip(),
        body_md=body.body_md.strip(),
        actions=body.actions,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return MacroOut.model_validate(row)


async def _macro(db: DB, macro_id: uuid.UUID, staff: Staff) -> Macro:
    row = await db.get(Macro, macro_id)
    if row is None or (
        row.department_id is not None
        and not staff.sees_all_departments
        and row.department_id != staff.user.department_id
    ):
        raise NotFoundError("Macro not found.")
    return row


@router.get("/tickets/{ticket_id}/macros/{macro_id}/preview", response_model=MacroPreviewOut)
async def preview_macro(
    ticket_id: uuid.UUID, macro_id: uuid.UUID, db: DB, staff: Read
) -> MacroPreviewOut:
    ticket = await tickets.get(db, ticket_id)
    tickets.ensure_staff_scope(
        ticket, department_id=staff.user.department_id, global_access=staff.sees_all_departments
    )
    macro = await _macro(db, macro_id, staff)
    return MacroPreviewOut(
        body_md=await workspace.render_macro(db, macro, ticket, staff.user), actions=macro.actions
    )


@router.post("/tickets/{ticket_id}/macros/{macro_id}/apply", response_model=CommentOut)
async def apply_macro(
    ticket_id: uuid.UUID, macro_id: uuid.UUID, body: MacroApplyIn, db: DB, staff: Write
) -> CommentOut:
    ticket = await tickets.get(db, ticket_id)
    tickets.ensure_staff_scope(
        ticket, department_id=staff.user.department_id, global_access=staff.sees_all_departments
    )
    if body.expected_revision is not None and body.expected_revision != ticket.revision:
        raise AppError(
            "This ticket changed while you were writing.", code="ticket_changed", status_code=409
        )
    macro = await _macro(db, macro_id, staff)
    before = {row.id for row in await tickets.list_comments(db, ticket.id, True)}
    await workspace.apply_macro(
        db, macro, ticket, staff.user, staff.actor, internal=body.is_internal
    )
    comments = await tickets.list_comments(db, ticket.id, True)
    comment = next(row for row in comments if row.id not in before)
    await db.commit()
    out = CommentOut.model_validate(comment)
    out.author_name = staff.user.full_name
    return out


@router.put("/presence", response_model=PresenceOut)
async def set_presence(body: PresenceIn, db: DB, staff: Write) -> PresenceOut:
    row = await workspace.presence(db, staff.tenant.id, staff.user.id, body.status, body.capacity)
    await db.commit()
    return PresenceOut.model_validate(row)


@router.get("/notifications", response_model=NotificationList)
async def notifications(db: DB, staff: Read) -> NotificationList:
    rows = list(
        (
            await db.scalars(
                select(StaffNotification)
                .where(StaffNotification.user_id == staff.user.id)
                .order_by(StaffNotification.created_at.desc())
                .limit(50)
            )
        ).all()
    )
    unread = int(
        (
            await db.scalar(
                select(func.count())
                .select_from(StaffNotification)
                .where(
                    StaffNotification.user_id == staff.user.id, StaffNotification.read_at.is_(None)
                )
            )
        )
        or 0
    )
    return NotificationList(
        items=[NotificationOut.model_validate(row) for row in rows], unread=unread
    )


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_notification(notification_id: uuid.UUID, db: DB, staff: Read) -> Response:
    row = await db.get(StaffNotification, notification_id)
    if row is None or row.user_id != staff.user.id:
        raise NotFoundError("Notification not found.")
    row.read_at = func.now()
    await db.commit()
    return Response(status_code=204)


@router.get("/notification-preferences", response_model=NotificationPreferenceOut)
async def staff_notification_preferences(db: DB, staff: Read) -> NotificationPreferenceOut:
    row = (
        await db.execute(
            select(StaffNotificationPreference).where(
                StaffNotificationPreference.user_id == staff.user.id
            )
        )
    ).scalar_one_or_none()
    return NotificationPreferenceOut.model_validate(row or NotificationPreferenceIn())


@router.put("/notification-preferences", response_model=NotificationPreferenceOut)
async def update_staff_notification_preferences(
    body: NotificationPreferenceIn, db: DB, staff: Read
) -> NotificationPreferenceOut:
    row = (
        await db.execute(
            select(StaffNotificationPreference).where(
                StaffNotificationPreference.user_id == staff.user.id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = StaffNotificationPreference(
            tenant_id=staff.tenant.id, user_id=staff.user.id, **body.model_dump()
        )
        db.add(row)
    else:
        for key, value in body.model_dump().items():
            setattr(row, key, value)
    await db.commit()
    return NotificationPreferenceOut.model_validate(row)
