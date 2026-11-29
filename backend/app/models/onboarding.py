"""M3: company onboarding. Departments, SLA targets, business hours, uploads and the
imported ticket history."""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

UPLOAD_STATUSES = ("uploaded", "validating", "needs_mapping", "ready", "failed")
PRIORITIES = ("P1", "P2", "P3", "P4")


class Department(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "department"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)

    name: Mapped[str] = mapped_column(String(80))
    # Required before onboarding completes: a later zero-shot classifier routes on it.
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    email_alias: Mapped[str | None] = mapped_column(String(320))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    round_robin_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )


class DepartmentAlias(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Maps a raw department value from uploaded tickets (normalised) to a department."""

    __tablename__ = "department_alias"
    __table_args__ = (UniqueConstraint("tenant_id", "raw_value"),)

    # Normalised with ingest.normalise_department; Text because case folding can
    # lengthen a value (ß -> ss).
    raw_value: Mapped[str] = mapped_column(Text)
    department_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("department.id", ondelete="CASCADE"), index=True
    )


class BusinessHours(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Opening hours. department_id NULL is the tenant-wide default."""

    __tablename__ = "business_hours"
    __table_args__ = (
        Index(
            "uq_business_hours_tenant_default",
            "tenant_id",
            unique=True,
            postgresql_where=text("department_id IS NULL"),
        ),
        UniqueConstraint("tenant_id", "department_id"),
    )

    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("department.id", ondelete="CASCADE")
    )
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    # {"mon": [{"start": "09:00", "end": "18:00"}], ..., "sun": []}
    weekly_schedule: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # [{"date": "2026-01-26", "name": "Republic Day"}]
    holidays: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    risk_thresholds: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=lambda: {"medium": 0.4, "high": 0.7},
        server_default='{"medium":0.4,"high":0.7}',
    )


class SlaPolicy(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "sla_policy"
    __table_args__ = (
        UniqueConstraint("tenant_id", "priority"),
        CheckConstraint("priority IN ('P1', 'P2', 'P3', 'P4')", name="priority"),
        CheckConstraint("first_response_mins > 0", name="first_response_positive"),
        CheckConstraint("resolution_mins > first_response_mins", name="resolution_after_response"),
    )

    priority: Mapped[str] = mapped_column(String(2))
    first_response_mins: Mapped[int] = mapped_column(Integer)
    resolution_mins: Mapped[int] = mapped_column(Integer)
    business_hours_only: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class DatasetUpload(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "dataset_upload"
    __table_args__ = (
        CheckConstraint(
            "status IN ('uploaded', 'validating', 'needs_mapping', 'ready', 'failed')",
            name="status",
        ),
    )

    file_key: Mapped[str] = mapped_column(String(500), unique=True)
    original_name: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    row_count: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="uploaded")
    # {"<source column>": "text" | "title" | ... | "ignore"}
    column_mapping: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    # Counts from the import job (see app/jobs/onboarding.py), or {"error": "..."}.
    validation_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # What the profiling job found: file type, encoding, delimiter, columns, samples.
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL")
    )


class HistoricalTicket(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "historical_ticket"
    __table_args__ = (
        Index("ix_historical_ticket_tenant_upload", "tenant_id", "upload_id"),
        Index("ix_historical_ticket_tenant_department", "tenant_id", "department_id"),
        Index("ix_historical_ticket_tenant_department_key", "tenant_id", "department_key"),
        Index("ix_historical_ticket_tenant_issue_node", "tenant_id", "issue_node_id"),
        CheckConstraint("priority IN ('P1', 'P2', 'P3', 'P4')", name="priority"),
    )

    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dataset_upload.id", ondelete="CASCADE")
    )
    external_id: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("department.id", ondelete="SET NULL")
    )
    raw_department: Mapped[str | None] = mapped_column(Text)
    # normalise_department(raw_department), computed in Python at import time so alias
    # matching uses exactly one normaliser (see app/services/departments.py).
    department_key: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str | None] = mapped_column(String(2))
    channel: Mapped[str | None] = mapped_column(String(60))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # M4: the leaf this ticket belongs to in the published issue tree, and its embedding.
    issue_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_node.id", ondelete="SET NULL")
    )
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))


class OnboardingState(Timestamps, TenantScoped, Base):
    __tablename__ = "onboarding_state"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenant.id", ondelete="CASCADE"), primary_key=True
    )
    current_step: Mapped[str] = mapped_column(String(20), default="upload")
    completed_steps: Mapped[list[str]] = mapped_column(JSONB, default=list)
    used_starter_template: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    starter_template_key: Mapped[str | None] = mapped_column(String(40))
    # The upload the wizard is working on, so it resumes on the same file.
    active_upload_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dataset_upload.id", ondelete="SET NULL")
    )
