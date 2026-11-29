"""M6: tickets, their history, comments, attachments, SLA timers, the email outbox and
the append-only domain event log."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

TICKET_STATUSES = (
    "submitted",
    "with_team",
    "in_progress",
    "waiting_on_customer",
    "resolved",
    "closed",
)
CHANNELS = ("portal", "email", "chat", "api")
EVENT_TYPES = ("created", "status", "assigned", "routed", "priority", "comment", "attachment")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Ticket(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "ticket"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        CheckConstraint(_in("status", TICKET_STATUSES), name="status"),
        CheckConstraint(_in("channel", CHANNELS), name="channel"),
        CheckConstraint("priority IN ('P1', 'P2', 'P3', 'P4')", name="priority"),
        CheckConstraint(
            "routed_by IN ('rule', 'model', 'model_low_confidence', 'human')", name="routed_by"
        ),
        Index("ix_ticket_tenant_customer", "tenant_id", "customer_id"),
        Index("ix_ticket_tenant_status", "tenant_id", "status"),
    )

    number: Mapped[int] = mapped_column(Integer)
    display_id: Mapped[str] = mapped_column(String(20))
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customer.id", ondelete="CASCADE")
    )
    issue_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_node.id", ondelete="SET NULL")
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("department.id", ondelete="SET NULL")
    )
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL")
    )
    sla_policy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_policy.id", ondelete="SET NULL")
    )
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(20))
    channel: Mapped[str] = mapped_column(String(10))
    routed_by: Mapped[str] = mapped_column(String(24), default="rule")
    routing_confidence: Mapped[float | None] = mapped_column(Float)
    # Where the ticket came from: issue path, steps tried, chat session and transcript
    # reference, customer-confirmed summary (the chatbot fills the last ones in M7).
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    first_responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TicketEvent(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "ticket_event"
    __table_args__ = (
        CheckConstraint(_in("type", EVENT_TYPES), name="type"),
        CheckConstraint("actor_type IN ('customer', 'user', 'system')", name="actor_type"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(20))
    from_value: Mapped[str | None] = mapped_column(Text)
    to_value: Mapped[str | None] = mapped_column(Text)
    actor_type: Mapped[str] = mapped_column(String(10))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TicketComment(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "ticket_comment"
    __table_args__ = (
        CheckConstraint("author_type IN ('customer', 'user', 'system')", name="author_type"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    author_type: Mapped[str] = mapped_column(String(10))
    author_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    body_md: Mapped[str] = mapped_column(Text)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class Attachment(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "attachment"

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    comment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket_comment.id", ondelete="SET NULL")
    )
    file_key: Mapped[str] = mapped_column(String(500), unique=True)
    original_name: Mapped[str] = mapped_column(String(255))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    uploaded_by_type: Mapped[str] = mapped_column(String(10))
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class SlaTimer(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "sla_timer"
    __table_args__ = (
        UniqueConstraint("ticket_id", "kind"),
        CheckConstraint("kind IN ('first_response', 'resolution')", name="kind"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(20))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    met_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    breached: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class NotificationOutbox(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Emails waiting to be sent. Written in the same transaction as the change that
    caused them; the worker sends them after commit (app/jobs/outbox.py)."""

    __tablename__ = "notification_outbox"
    __table_args__ = (
        CheckConstraint("channel = 'email'", name="channel"),
        CheckConstraint("status IN ('pending', 'sent', 'failed')", name="status"),
        Index("ix_notification_outbox_tenant_status", "tenant_id", "status"),
    )

    channel: Mapped[str] = mapped_column(String(10), default="email")
    to: Mapped[str] = mapped_column(String(320))
    template: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DomainEvent(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Append-only (the app role cannot UPDATE or DELETE). Later stages read it."""

    __tablename__ = "domain_event"
    __table_args__ = (Index("ix_domain_event_tenant_created", "tenant_id", "created_at"),)

    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class CsatResponse(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "csat_response"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ticket_id"),
        CheckConstraint("score BETWEEN 1 AND 5", name="score"),
        CheckConstraint("channel IN ('portal', 'email')", name="channel"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE")
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customer.id", ondelete="CASCADE")
    )
    score: Mapped[int] = mapped_column(SmallInteger)
    comment: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(10))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationPreference(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "notification_preference"
    __table_args__ = (UniqueConstraint("tenant_id", "customer_id"),)

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customer.id", ondelete="CASCADE")
    )
    ticket_updates: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    csat_requests: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
