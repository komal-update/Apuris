"""M5: customer help centre. A search index over the published tree and published KB
articles, and the events customers generate while self-serving."""

import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

# Titles weigh more than bodies. 'english' stems ("charged" -> "charg"), which also
# matches prefixes typed in the search box.
SEARCH_TSV = (
    "setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
    "setweight(to_tsvector('english', coalesce(context, '')), 'C') || "
    "setweight(to_tsvector('english', coalesce(body, '')), 'B') || "
    "setweight(to_tsvector('simple', coalesce(phrases, '')), 'D')"
)
HELP_EVENT_TYPES = ("issue_view", "step_helped", "step_not_helped")


class SearchDocument(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """One searchable item: an active issue of the published tree, or a published article.

    Rebuilt for issues whenever a tree is published, and per article when it changes.
    """

    __tablename__ = "search_document"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "ref_id"),
        CheckConstraint("kind IN ('issue', 'article')", name="kind"),
        Index("ix_search_document_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_search_document_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    kind: Mapped[str] = mapped_column(String(10))
    ref_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    slug: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(Text)
    # Issues: description and fix steps. Articles: the markdown body (truncated).
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Issues: "Category > Group", shown under the result and weakly searchable.
    context: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Issues: keywords and a few representative customer phrasings (redacted) from the
    # issue's past tickets, so searches in the customer's words (and Hinglish) match.
    # Searchable only; never shown.
    phrases: Mapped[str] = mapped_column(Text, default="", server_default="")
    tsv: Mapped[str] = mapped_column(TSVECTOR, Computed(SEARCH_TSV, persisted=True))
    embedding: Mapped[list[float] | None] = mapped_column(Vector(384))


class HelpEvent(UUIDPrimaryKey, Timestamps, TenantScoped, Base):
    """Self-service signals (issue viewed, a step helped or didn't). Feeds the deflection
    metric later; written by anonymous visitors too, so it holds no personal data beyond
    an optional customer ID."""

    __tablename__ = "help_event"
    __table_args__ = (
        CheckConstraint("type IN ('issue_view', 'step_helped', 'step_not_helped')", name="type"),
        CheckConstraint("step_no IS NULL OR step_no BETWEEN 1 AND 3", name="step_no"),
        Index("ix_help_event_tenant_type_created", "tenant_id", "type", "created_at"),
    )

    type: Mapped[str] = mapped_column(String(20))
    issue_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("issue_node.id", ondelete="SET NULL")
    )
    # Stable across tree versions, so metrics survive republishing.
    issue_lineage_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    step_no: Mapped[int | None] = mapped_column(SmallInteger)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customer.id", ondelete="SET NULL")
    )
    # Random per-browser ID, so one visit's events can be grouped without identifying anyone.
    session_id: Mapped[str | None] = mapped_column(String(64))
