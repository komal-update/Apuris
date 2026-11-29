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
EVENT_TYPES = (
    "created",
    "status",
    "assigned",
    "routed",
    "priority",
    "comment",
    "attachment",
    "reviewed",
    "linked",
    "merged",
    "macro",
)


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
    first_response_business_minutes: Mapped[int | None] = mapped_column(Integer)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_business_minutes: Mapped[int | None] = mapped_column(Integer)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closure_code_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("closure_code.id", ondelete="SET NULL")
    )
    resolution_note: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class ClosureCode(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "closure_code"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)

    name: Mapped[str] = mapped_column(String(80))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class FeedbackLabel(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "feedback_label"
    __table_args__ = (
        CheckConstraint("task IN ('department', 'priority')", name="task"),
        CheckConstraint(
            "source IN ('reroute', 'priority_change', 'triage_assign', 'review')",
            name="source",
        ),
        Index("ix_feedback_label_tenant_ticket", "tenant_id", "ticket_id", "at"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE")
    )
    prediction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prediction.id", ondelete="SET NULL")
    )
    task: Mapped[str] = mapped_column(String(20))
    predicted_label: Mapped[str] = mapped_column(String(100))
    correct_label: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="CASCADE")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SavedView(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "saved_view"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "name"),)

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(100))
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    sort: Mapped[str] = mapped_column(String(30), default="risk")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class Macro(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "macro"

    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("department.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(120))
    body_md: Mapped[str] = mapped_column(Text)
    actions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    usage_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class AgentPresence(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "agent_presence"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id"),
        CheckConstraint("status IN ('online', 'away', 'offline')", name="status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(10), default="offline", server_default="offline")
    capacity: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TicketLink(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "ticket_link"
    __table_args__ = (
        UniqueConstraint("tenant_id", "ticket_id", "linked_ticket_id", "type"),
        CheckConstraint("type IN ('duplicate', 'related')", name="type"),
        CheckConstraint("ticket_id <> linked_ticket_id", name="different_tickets"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    linked_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(12))


class StaffNotification(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "staff_notification"
    __table_args__ = (Index("ix_staff_notification_user_unread", "user_id", "read_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="CASCADE")
    )
    type: Mapped[str] = mapped_column(String(30))
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE")
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StaffNotificationPreference(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "staff_notification_preference"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="CASCADE")
    )
    assignment_email: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    customer_reply_email: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    mention_email: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    escalation_email: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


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
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    remaining_minutes: Mapped[int | None] = mapped_column(Integer)
    cycle: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    latest_risk_score_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_risk.id", ondelete="SET NULL")
    )


class EscalationRule(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "escalation_rule"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)

    name: Mapped[str] = mapped_column(String(120))
    condition: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    actions: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class SlaEscalation(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "escalation"
    __table_args__ = (UniqueConstraint("ticket_id", "rule_id", "level"),)

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("escalation_rule.id", ondelete="CASCADE")
    )
    level: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    actions_taken: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SlaRisk(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "sla_risk"
    __table_args__ = (
        CheckConstraint("probability >= 0 AND probability <= 1", name="probability_range"),
        CheckConstraint("band IN ('low', 'medium', 'high')", name="band"),
        Index("ix_sla_risk_ticket_at", "tenant_id", "ticket_id", "at"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE"), index=True
    )
    timer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_timer.id", ondelete="CASCADE")
    )
    model_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_version.id", ondelete="SET NULL")
    )
    probability: Mapped[float] = mapped_column(Float)
    band: Mapped[str] = mapped_column(String(10))
    drivers: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SlaSnapshot(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "sla_snapshot"
    __table_args__ = (
        UniqueConstraint("timer_id", "cycle", "slot_at"),
        Index("ix_sla_snapshot_tenant_slot", "tenant_id", "slot_at"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="CASCADE")
    )
    timer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sla_timer.id", ondelete="CASCADE")
    )
    cycle: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    slot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    breached: Mapped[bool | None] = mapped_column(Boolean)
    label_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationOutbox(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Emails waiting to be sent. Written in the same transaction as the change that
    caused them; the worker sends them after commit (app/jobs/outbox.py)."""

    __tablename__ = "notification_outbox"
    __table_args__ = (
        CheckConstraint("channel IN ('email', 'slack')", name="channel"),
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
