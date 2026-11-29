"""Persistent customer assistant sessions and their audit trail."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class ChatSession(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "chat_session"
    __table_args__ = (
        CheckConstraint("channel IN ('portal', 'widget')", name="channel"),
        CheckConstraint(
            "state IN ('GREETING','MATCHING','CLARIFY','STEPS','DRAFT','SENT','SOLVED','ABANDONED')",
            name="state",
        ),
        CheckConstraint("outcome IN ('self_solved','ticket','abandoned')", name="outcome"),
        Index("ix_chat_session_idle", "tenant_id", "last_activity_at"),
    )

    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("customer.id", ondelete="CASCADE")
    )
    anonymous_id: Mapped[uuid.UUID | None]
    resume_digest: Mapped[str | None]
    channel: Mapped[str]
    language: Mapped[str]
    state: Mapped[str]
    issue_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("issue_node.id", ondelete="SET NULL")
    )
    outcome: Mapped[str | None]
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ticket.id", ondelete="SET NULL"), unique=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clarified: Mapped[bool] = mapped_column(default=False)
    helpful: Mapped[bool | None]
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    revision: Mapped[int] = mapped_column(default=0)


class ChatMessage(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "chat_message"
    __table_args__ = (
        CheckConstraint("sender IN ('customer','bot','system')", name="sender"),
        UniqueConstraint("session_id", "sequence"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_session.id", ondelete="CASCADE"))
    sender: Mapped[str]
    content_redacted: Mapped[str]
    content_encrypted: Mapped[bytes | None]
    sentiment: Mapped[float | None]
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    sequence: Mapped[int]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NavStep(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "nav_step"
    __table_args__ = (UniqueConstraint("session_id", "step_no"),)

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_session.id", ondelete="CASCADE"))
    issue_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("issue_node.id", ondelete="CASCADE")
    )
    step_no: Mapped[int]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BotAttempt(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "bot_attempt"
    __table_args__ = (
        UniqueConstraint("session_id", "attempt_no"),
        CheckConstraint("attempt_no BETWEEN 1 AND 3", name="number"),
        CheckConstraint("outcome IN ('helped','not_helped','no_answer')", name="outcome"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_session.id", ondelete="CASCADE"))
    resolution_step_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("resolution_step.id", ondelete="SET NULL")
    )
    attempt_no: Mapped[int]
    outcome: Mapped[str]


class TicketDraft(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "ticket_draft"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_session.id", ondelete="CASCADE"), unique=True
    )
    bot_summary: Mapped[str]
    user_summary: Mapped[str]
    steps_tried: Mapped[list[str]] = mapped_column(JSONB)
    predicted_department_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("department.id", ondelete="SET NULL")
    )
    predicted_priority: Mapped[str]
    confidence: Mapped[float | None]
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    attachments: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    confirmed: Mapped[bool] = mapped_column(default=False)
    blocking: Mapped[bool] = mapped_column(default=False)
    consent: Mapped[bool] = mapped_column(default=False)
    created_ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ticket.id", ondelete="SET NULL"), unique=True
    )


class ChatSettings(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "chat_settings"
    __table_args__ = (UniqueConstraint("tenant_id"),)

    widget_key: Mapped[str] = mapped_column(unique=True)
    allowed_origins: Mapped[list[str]] = mapped_column(JSONB, default=list)
    identity_public_key: Mapped[str | None]
    retain_original: Mapped[bool] = mapped_column(default=False)
