"""M4: the issue tree (category > group > issue), fix steps, KB articles and background
job progress.

Versions: a tenant has at most one `published` and at most one `draft` version; older
ones are `archived`. Customers only ever see the published version's active nodes.

Each version keeps its own ticket assignments in `issue_node_ticket`, so sample tickets,
merges, splits and "restore as draft" work per version. `historical_ticket.issue_node_id`
mirrors the *published* version's assignment (the training label later stages use).
"""

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

EMBEDDING_DIM = 384
VERSION_STATUSES = ("draft", "published", "archived")
VERSION_SOURCES = ("generated", "template", "manual")
NODE_SOURCES = ("generated", "edited", "manual")
JOB_STATUSES = ("queued", "running", "succeeded", "failed")


class IssueTreeVersion(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "issue_tree_version"
    __table_args__ = (
        UniqueConstraint("tenant_id", "version_no"),
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="status"),
        CheckConstraint("source IN ('generated', 'template', 'manual')", name="source"),
        Index(
            "uq_issue_tree_version_one_published",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
        Index(
            "uq_issue_tree_version_one_draft",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'draft'"),
        ),
    )

    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="draft")
    source: Mapped[str] = mapped_column(String(10))
    coverage_pct: Mapped[float | None] = mapped_column(Numeric(5, 2))
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL")
    )
    # The version this one was copied from (draft from published, restore).
    based_on_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_tree_version.id", ondelete="SET NULL")
    )
    # The generation job that produced it, so a retried job replaces its own output.
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IssueNode(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "issue_node"
    __table_args__ = (
        UniqueConstraint("version_id", "slug"),
        CheckConstraint("depth BETWEEN 1 AND 3", name="depth"),
        CheckConstraint("(depth = 1) = (parent_id IS NULL)", name="root_has_no_parent"),
        CheckConstraint("source IN ('generated', 'edited', 'manual')", name="source"),
        CheckConstraint(
            "default_priority IS NULL OR default_priority IN ('P1', 'P2', 'P3', 'P4')",
            name="priority",
        ),
        Index("ix_issue_node_version_parent", "version_id", "parent_id", "sort_order"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_tree_version.id", ondelete="CASCADE")
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_node.id", ondelete="CASCADE")
    )
    depth: Mapped[int] = mapped_column(SmallInteger)
    title: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    icon: Mapped[str | None] = mapped_column(String(40))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    default_department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("department.id", ondelete="SET NULL")
    )
    default_priority: Mapped[str | None] = mapped_column(String(2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    source: Mapped[str] = mapped_column(String(10), default="manual")
    ticket_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    keywords: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list, server_default="{}")
    centroid: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    # Share (0..1) of the node's historical tickets handled by default_department_id.
    # The rule-based router reports it as its confidence.
    department_purity: Mapped[float | None] = mapped_column(Float)
    # Same value in every copy of a node across versions (draft from published, restore).
    lineage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)


class ResolutionStep(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "resolution_step"
    __table_args__ = (
        UniqueConstraint("issue_node_id", "step_no"),
        CheckConstraint("step_no BETWEEN 1 AND 3", name="step_no"),
    )

    issue_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_node.id", ondelete="CASCADE"), index=True
    )
    step_no: Mapped[int] = mapped_column(SmallInteger)
    instruction_md: Mapped[str] = mapped_column(Text)
    kb_article_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kb_article.id", ondelete="SET NULL")
    )
    # Generated steps need an admin to read them before the tree can be published.
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class KbArticle(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    __tablename__ = "kb_article"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug"),
        CheckConstraint("status IN ('draft', 'published')", name="status"),
    )

    title: Mapped[str] = mapped_column(String(160))
    slug: Mapped[str] = mapped_column(String(80))
    body_md: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[str] = mapped_column(String(10), default="draft")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IssueNodeTicket(Timestamps, TenantScoped, Base):
    """Which leaf each historical ticket belongs to, per tree version."""

    __tablename__ = "issue_node_ticket"
    __table_args__ = (Index("ix_issue_node_ticket_node", "issue_node_id"),)

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("issue_tree_version.id", ondelete="CASCADE"),
        primary_key=True,
    )
    historical_ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("historical_ticket.id", ondelete="CASCADE"),
        primary_key=True,
    )
    issue_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_node.id", ondelete="CASCADE")
    )


class JobRun(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Progress of a background job, polled by the UI (stage + percent)."""

    __tablename__ = "job_run"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        # One active job of each kind per tenant: a second "generate" returns the first.
        Index(
            "uq_job_run_active_kind",
            "tenant_id",
            "kind",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10), default="queued")
    stage: Mapped[str | None] = mapped_column(String(40))
    progress: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
