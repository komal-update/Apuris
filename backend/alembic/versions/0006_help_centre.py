"""Help centre (M5): search index over the published tree and KB, and help events.

Both tables are tenant-owned with the RLS policy (ADR 0006).

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-28 23:39:46.063172
"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.rls import disable_tenant_rls, enable_tenant_rls

TABLES = ["search_document", "help_event"]

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "search_document",
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("ref_id", sa.UUID(), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("context", sa.Text(), server_default="", nullable=False),
        sa.Column("phrases", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', coalesce(title, '')), 'A') || setweight(to_tsvector('english', coalesce(context, '')), 'C') || setweight(to_tsvector('english', coalesce(body, '')), 'B') || setweight(to_tsvector('simple', coalesce(phrases, '')), 'D')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.CheckConstraint("kind IN ('issue', 'article')", name=op.f("ck_search_document_kind")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_search_document_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_document")),
        sa.UniqueConstraint(
            "tenant_id", "kind", "ref_id", name=op.f("uq_search_document_tenant_id_kind_ref_id")
        ),
    )
    op.create_index(
        "ix_search_document_embedding",
        "search_document",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        op.f("ix_search_document_tenant_id"), "search_document", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_search_document_tsv", "search_document", ["tsv"], unique=False, postgresql_using="gin"
    )
    op.create_table(
        "help_event",
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("issue_node_id", sa.UUID(), nullable=True),
        sa.Column("issue_lineage_id", sa.UUID(), nullable=True),
        sa.Column("step_no", sa.SmallInteger(), nullable=True),
        sa.Column("customer_id", sa.UUID(), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "type IN ('issue_view', 'step_helped', 'step_not_helped')",
            name=op.f("ck_help_event_type"),
        ),
        sa.CheckConstraint(
            "step_no IS NULL OR step_no BETWEEN 1 AND 3", name=op.f("ck_help_event_step_no")
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_help_event_customer_id_customer"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["issue_node_id"],
            ["issue_node.id"],
            name=op.f("fk_help_event_issue_node_id_issue_node"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_help_event_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_help_event")),
    )
    op.create_index(op.f("ix_help_event_tenant_id"), "help_event", ["tenant_id"], unique=False)
    op.create_index(
        "ix_help_event_tenant_type_created",
        "help_event",
        ["tenant_id", "type", "created_at"],
        unique=False,
    )
    for table in TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        for statement in disable_tenant_rls(table):
            op.execute(statement)
    op.drop_index("ix_help_event_tenant_type_created", table_name="help_event")
    op.drop_index(op.f("ix_help_event_tenant_id"), table_name="help_event")
    op.drop_table("help_event")
    op.drop_index("ix_search_document_tsv", table_name="search_document", postgresql_using="gin")
    op.drop_index(op.f("ix_search_document_tenant_id"), table_name="search_document")
    op.drop_index(
        "ix_search_document_embedding",
        table_name="search_document",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_table("search_document")
