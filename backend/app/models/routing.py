"""Per-tenant model registry, live routing flags and auditable predictions."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey


class MLModel(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "ml_model"
    __table_args__ = (
        Index(
            "uq_ml_model_tenant_task",
            "tenant_id",
            "task",
            unique=True,
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        Index(
            "uq_ml_model_global_task",
            "task",
            unique=True,
            postgresql_where=text("tenant_id IS NULL"),
        ),
    )

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenant.id", ondelete="CASCADE")
    )
    task: Mapped[str] = mapped_column(String(20))
    strategy: Mapped[str] = mapped_column(String(30))


class ModelVersion(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "model_version"
    __table_args__ = (
        Index(
            "uq_model_version_live",
            "model_id",
            unique=True,
            postgresql_where=text("is_live"),
        ),
    )

    model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ml_model.id", ondelete="CASCADE")
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenant.id", ondelete="CASCADE")
    )
    version: Mapped[str] = mapped_column(String(40))
    artifact_uri: Mapped[str | None] = mapped_column(String(500))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    data_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    is_live: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MLRoutingConfig(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "ml_routing_config"
    __table_args__ = (UniqueConstraint("tenant_id"),)

    classifier_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    confidence_threshold: Mapped[float] = mapped_column(Float, default=0.60, server_default="0.60")


class Prediction(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "prediction"
    __table_args__ = (Index("ix_prediction_tenant_ticket", "tenant_id", "ticket_id"),)

    ticket_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ticket.id", ondelete="SET NULL")
    )
    model_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_version.id", ondelete="SET NULL")
    )
    task: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(100))
    confidence: Mapped[float] = mapped_column(Float)
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
