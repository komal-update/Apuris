"""Rollup-backed analytics definitions, snapshots and alert state."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class KpiDefinition(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "kpi_definition"
    __table_args__ = (UniqueConstraint("code"),)

    code: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text)
    formula_notes: Mapped[str] = mapped_column(Text)


class RollupColumns:
    bucket_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    dimension_key: Mapped[str] = mapped_column(String(500))
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    ticket_created: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    backlog_delta: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_reply_met: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_reply_breached: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    resolution_met: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    resolution_breached: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    resolved_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_reply_histogram: Mapped[dict[str, int]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    resolution_histogram: Mapped[dict[str, int]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    reopened: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    csat_sum: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    csat_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    chat_sessions: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    chat_self_solved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    chat_abandoned: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    model_routed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rerouted: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    triage: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    assigned: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class KpiSnapshotHourly(UUIDPrimaryKey, Timestamps, TenantScoped, RollupColumns, Base):
    __tablename__ = "kpi_snapshot_hourly"
    __table_args__ = (
        UniqueConstraint("tenant_id", "bucket_at", "dimension_key"),
        Index("ix_kpi_hourly_tenant_bucket", "tenant_id", "bucket_at"),
    )


class KpiSnapshotDaily(UUIDPrimaryKey, Timestamps, TenantScoped, RollupColumns, Base):
    __tablename__ = "kpi_snapshot_daily"
    __table_args__ = (
        UniqueConstraint("tenant_id", "bucket_at", "dimension_key"),
        Index("ix_kpi_daily_tenant_bucket", "tenant_id", "bucket_at"),
    )


class AlertRule(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "alert_rule"
    __table_args__ = (Index("ix_alert_rule_tenant_active", "tenant_id", "is_active"),)

    kpi_code: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(120))
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    condition: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    channels: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    recipients: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")


class KpiAlert(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "kpi_alert"
    __table_args__ = (
        UniqueConstraint("tenant_id", "rule_id", "period_at"),
        Index("ix_kpi_alert_tenant_period", "tenant_id", "period_at"),
    )

    rule_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("alert_rule.id", ondelete="CASCADE")
    )
    kpi_code: Mapped[str] = mapped_column(String(50))
    period_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    value: Mapped[float] = mapped_column(Float)
    message: Mapped[str] = mapped_column(Text)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
