"""Issue tree (M4): tree versions, nodes, fix steps, KB articles, per-version ticket
assignments, background job progress, ticket embeddings and the issue-tree permissions.

Every new table is tenant-owned and gets a row-level security policy (ADR 0006). The
pgvector extension is created by the database bootstrap (infra/postgres/init), because
only a superuser can create it.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28 20:29:03.786506
"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.rls import disable_tenant_rls, enable_tenant_rls

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TABLES = [
    "issue_tree_version",
    "issue_node",
    "resolution_step",
    "kb_article",
    "issue_node_ticket",
    "job_run",
]

# Frozen copy of the permissions this revision adds, and which default roles get them.
PERMISSIONS = {
    "issue_tree:read": "View the issue tree, its versions and sample tickets",
    "issue_tree:write": "Generate, edit and publish the issue tree",
    "kb:read": "View knowledge-base articles",
    "kb:write": "Create, edit and publish knowledge-base articles",
}
GRANTS = {
    "owner": list(PERMISSIONS),
    "admin": list(PERMISSIONS),
    "agent": ["issue_tree:read", "kb:read"],
    "viewer": ["issue_tree:read", "kb:read"],
}


def upgrade() -> None:
    op.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_extension WHERE extname = 'vector') THEN "
        "RAISE EXCEPTION 'The pgvector extension is missing: run infra/postgres/init/01-roles.sh "
        "as a superuser (or CREATE EXTENSION vector) before migrating.'; END IF; END $$"
    )
    op.create_table(
        "issue_tree_version",
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("coverage_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column(
            "stats", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("based_on_id", sa.UUID(), nullable=True),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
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
            "source IN ('generated', 'template', 'manual')",
            name=op.f("ck_issue_tree_version_source"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name=op.f("ck_issue_tree_version_status"),
        ),
        sa.ForeignKeyConstraint(
            ["based_on_id"],
            ["issue_tree_version.id"],
            name=op.f("fk_issue_tree_version_based_on_id_issue_tree_version"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["user.id"],
            name=op.f("fk_issue_tree_version_created_by_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_issue_tree_version_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_issue_tree_version")),
        sa.UniqueConstraint(
            "tenant_id", "version_no", name=op.f("uq_issue_tree_version_tenant_id_version_no")
        ),
    )
    op.create_index(
        op.f("ix_issue_tree_version_tenant_id"), "issue_tree_version", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_issue_tree_version_one_draft",
        "issue_tree_version",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status = 'draft'"),
    )
    op.create_index(
        "uq_issue_tree_version_one_published",
        "issue_tree_version",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
    )
    op.create_table(
        "job_run",
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("stage", sa.String(length=40), nullable=True),
        sa.Column("progress", sa.Float(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "result", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
            "status IN ('queued', 'running', 'succeeded', 'failed')", name=op.f("ck_job_run_status")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["user.id"],
            name=op.f("fk_job_run_created_by_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_job_run_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_run")),
    )
    op.create_index(op.f("ix_job_run_tenant_id"), "job_run", ["tenant_id"], unique=False)
    op.create_index(
        "uq_job_run_active_kind",
        "job_run",
        ["tenant_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "kb_article",
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("body_md", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("status IN ('draft', 'published')", name=op.f("ck_kb_article_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_kb_article_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["user.id"],
            name=op.f("fk_kb_article_updated_by_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_article")),
        sa.UniqueConstraint("tenant_id", "slug", name=op.f("uq_kb_article_tenant_id_slug")),
    )
    op.create_index(op.f("ix_kb_article_tenant_id"), "kb_article", ["tenant_id"], unique=False)
    op.create_table(
        "issue_node",
        sa.Column("version_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("depth", sa.SmallInteger(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("icon", sa.String(length=40), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("default_department_id", sa.UUID(), nullable=True),
        sa.Column("default_priority", sa.String(length=2), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("ticket_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("keywords", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("centroid", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
        sa.Column("department_purity", sa.Float(), nullable=True),
        sa.Column("lineage_id", sa.UUID(), nullable=False),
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
            "default_priority IS NULL OR default_priority IN ('P1', 'P2', 'P3', 'P4')",
            name=op.f("ck_issue_node_priority"),
        ),
        sa.CheckConstraint(
            "source IN ('generated', 'edited', 'manual')", name=op.f("ck_issue_node_source")
        ),
        sa.CheckConstraint(
            "(depth = 1) = (parent_id IS NULL)", name=op.f("ck_issue_node_root_has_no_parent")
        ),
        sa.CheckConstraint("depth BETWEEN 1 AND 3", name=op.f("ck_issue_node_depth")),
        sa.ForeignKeyConstraint(
            ["default_department_id"],
            ["department.id"],
            name=op.f("fk_issue_node_default_department_id_department"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["issue_node.id"],
            name=op.f("fk_issue_node_parent_id_issue_node"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_issue_node_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["issue_tree_version.id"],
            name=op.f("fk_issue_node_version_id_issue_tree_version"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_issue_node")),
        sa.UniqueConstraint("version_id", "slug", name=op.f("uq_issue_node_version_id_slug")),
    )
    op.create_index(op.f("ix_issue_node_tenant_id"), "issue_node", ["tenant_id"], unique=False)
    op.create_index(
        "ix_issue_node_version_parent",
        "issue_node",
        ["version_id", "parent_id", "sort_order"],
        unique=False,
    )
    op.create_table(
        "resolution_step",
        sa.Column("issue_node_id", sa.UUID(), nullable=False),
        sa.Column("step_no", sa.SmallInteger(), nullable=False),
        sa.Column("instruction_md", sa.Text(), nullable=False),
        sa.Column("kb_article_id", sa.UUID(), nullable=True),
        sa.Column("needs_review", sa.Boolean(), server_default="false", nullable=False),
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
        sa.CheckConstraint("step_no BETWEEN 1 AND 3", name=op.f("ck_resolution_step_step_no")),
        sa.ForeignKeyConstraint(
            ["issue_node_id"],
            ["issue_node.id"],
            name=op.f("fk_resolution_step_issue_node_id_issue_node"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["kb_article_id"],
            ["kb_article.id"],
            name=op.f("fk_resolution_step_kb_article_id_kb_article"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_resolution_step_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resolution_step")),
        sa.UniqueConstraint(
            "issue_node_id", "step_no", name=op.f("uq_resolution_step_issue_node_id_step_no")
        ),
    )
    op.create_index(
        op.f("ix_resolution_step_issue_node_id"), "resolution_step", ["issue_node_id"], unique=False
    )
    op.create_index(
        op.f("ix_resolution_step_tenant_id"), "resolution_step", ["tenant_id"], unique=False
    )
    op.create_table(
        "issue_node_ticket",
        sa.Column("version_id", sa.UUID(), nullable=False),
        sa.Column("historical_ticket_id", sa.UUID(), nullable=False),
        sa.Column("issue_node_id", sa.UUID(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["historical_ticket_id"],
            ["historical_ticket.id"],
            name=op.f("fk_issue_node_ticket_historical_ticket_id_historical_ticket"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["issue_node_id"],
            ["issue_node.id"],
            name=op.f("fk_issue_node_ticket_issue_node_id_issue_node"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_issue_node_ticket_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["issue_tree_version.id"],
            name=op.f("fk_issue_node_ticket_version_id_issue_tree_version"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "version_id", "historical_ticket_id", name=op.f("pk_issue_node_ticket")
        ),
    )
    op.create_index(
        "ix_issue_node_ticket_node", "issue_node_ticket", ["issue_node_id"], unique=False
    )
    op.create_index(
        op.f("ix_issue_node_ticket_tenant_id"), "issue_node_ticket", ["tenant_id"], unique=False
    )
    op.add_column("historical_ticket", sa.Column("issue_node_id", sa.UUID(), nullable=True))
    op.add_column(
        "historical_ticket",
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_historical_ticket_issue_node_id_issue_node"),
        "historical_ticket",
        "issue_node",
        ["issue_node_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_historical_ticket_tenant_issue_node",
        "historical_ticket",
        ["tenant_id", "issue_node_id"],
    )
    for table in TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)

    # Permissions: add to the catalogue and grant to every existing tenant's default roles
    # (runs as the owner role, which RLS doesn't restrict).
    permission = sa.table(
        "permission", sa.column("code", sa.String), sa.column("description", sa.String)
    )
    op.bulk_insert(
        permission, [{"code": code, "description": text} for code, text in PERMISSIONS.items()]
    )
    for role_name, codes in GRANTS.items():
        op.execute(
            sa.text(
                "INSERT INTO role_permission (tenant_id, role_id, permission_id) "
                "SELECT r.tenant_id, r.id, p.id FROM role r JOIN permission p "
                "ON p.code = ANY(:codes) WHERE r.name = :role ON CONFLICT DO NOTHING"
            ).bindparams(role=role_name, codes=codes)
        )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM role_permission WHERE permission_id IN "
            "(SELECT id FROM permission WHERE code = ANY(:codes))"
        ).bindparams(codes=list(PERMISSIONS))
    )
    op.execute(
        sa.text("DELETE FROM permission WHERE code = ANY(:codes)").bindparams(
            codes=list(PERMISSIONS)
        )
    )
    for table in TABLES:
        for statement in disable_tenant_rls(table):
            op.execute(statement)
    op.drop_index("ix_historical_ticket_tenant_issue_node", table_name="historical_ticket")
    op.drop_constraint(
        op.f("fk_historical_ticket_issue_node_id_issue_node"),
        "historical_ticket",
        type_="foreignkey",
    )
    op.drop_column("historical_ticket", "embedding")
    op.drop_column("historical_ticket", "issue_node_id")
    op.drop_index(op.f("ix_issue_node_ticket_tenant_id"), table_name="issue_node_ticket")
    op.drop_index("ix_issue_node_ticket_node", table_name="issue_node_ticket")
    op.drop_table("issue_node_ticket")
    op.drop_index(op.f("ix_resolution_step_tenant_id"), table_name="resolution_step")
    op.drop_index(op.f("ix_resolution_step_issue_node_id"), table_name="resolution_step")
    op.drop_table("resolution_step")
    op.drop_index("ix_issue_node_version_parent", table_name="issue_node")
    op.drop_index(op.f("ix_issue_node_tenant_id"), table_name="issue_node")
    op.drop_table("issue_node")
    op.drop_index(op.f("ix_kb_article_tenant_id"), table_name="kb_article")
    op.drop_table("kb_article")
    op.drop_index(
        "uq_job_run_active_kind",
        table_name="job_run",
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.drop_index(op.f("ix_job_run_tenant_id"), table_name="job_run")
    op.drop_table("job_run")
    op.drop_index(
        "uq_issue_tree_version_one_published",
        table_name="issue_tree_version",
        postgresql_where=sa.text("status = 'published'"),
    )
    op.drop_index(
        "uq_issue_tree_version_one_draft",
        table_name="issue_tree_version",
        postgresql_where=sa.text("status = 'draft'"),
    )
    op.drop_index(op.f("ix_issue_tree_version_tenant_id"), table_name="issue_tree_version")
    op.drop_table("issue_tree_version")
