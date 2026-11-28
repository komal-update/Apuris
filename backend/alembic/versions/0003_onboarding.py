"""Onboarding: departments, SLA policies, business hours, uploads, historical tickets,
wizard state. Every table is tenant-owned and gets a row-level security policy.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28 15:41:28.365579
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.rls import disable_tenant_rls, enable_tenant_rls

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "department",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("email_alias", sa.String(length=320), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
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
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_department_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_department")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_department_tenant_id_name")),
    )
    op.create_index(op.f("ix_department_tenant_id"), "department", ["tenant_id"], unique=False)
    op.create_table(
        "sla_policy",
        sa.Column("priority", sa.String(length=2), nullable=False),
        sa.Column("first_response_mins", sa.Integer(), nullable=False),
        sa.Column("resolution_mins", sa.Integer(), nullable=False),
        sa.Column("business_hours_only", sa.Boolean(), server_default="true", nullable=False),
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
            "priority IN ('P1', 'P2', 'P3', 'P4')", name=op.f("ck_sla_policy_priority")
        ),
        sa.CheckConstraint(
            "first_response_mins > 0", name=op.f("ck_sla_policy_first_response_positive")
        ),
        sa.CheckConstraint(
            "resolution_mins > first_response_mins",
            name=op.f("ck_sla_policy_resolution_after_response"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_sla_policy_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sla_policy")),
        sa.UniqueConstraint("tenant_id", "priority", name=op.f("uq_sla_policy_tenant_id_priority")),
    )
    op.create_index(op.f("ix_sla_policy_tenant_id"), "sla_policy", ["tenant_id"], unique=False)
    op.create_table(
        "business_hours",
        sa.Column("department_id", sa.UUID(), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("weekly_schedule", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("holidays", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["department.id"],
            name=op.f("fk_business_hours_department_id_department"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_business_hours_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_business_hours")),
        sa.UniqueConstraint(
            "tenant_id", "department_id", name=op.f("uq_business_hours_tenant_id_department_id")
        ),
    )
    op.create_index(
        op.f("ix_business_hours_tenant_id"), "business_hours", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_business_hours_tenant_default",
        "business_hours",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("department_id IS NULL"),
    )
    op.create_table(
        "department_alias",
        sa.Column("raw_value", sa.String(length=200), nullable=False),
        sa.Column("department_id", sa.UUID(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["department.id"],
            name=op.f("fk_department_alias_department_id_department"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_department_alias_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_department_alias")),
        sa.UniqueConstraint(
            "tenant_id", "raw_value", name=op.f("uq_department_alias_tenant_id_raw_value")
        ),
    )
    op.create_index(
        op.f("ix_department_alias_department_id"),
        "department_alias",
        ["department_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_department_alias_tenant_id"), "department_alias", ["tenant_id"], unique=False
    )
    op.create_table(
        "dataset_upload",
        sa.Column("file_key", sa.String(length=500), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("column_mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("validation_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("profile", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("uploaded_by", sa.UUID(), nullable=True),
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
            "status IN ('uploaded', 'validating', 'needs_mapping', 'ready', 'failed')",
            name=op.f("ck_dataset_upload_status"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_dataset_upload_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["user.id"],
            name=op.f("fk_dataset_upload_uploaded_by_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_upload")),
        sa.UniqueConstraint("file_key", name=op.f("uq_dataset_upload_file_key")),
    )
    op.create_index(
        op.f("ix_dataset_upload_tenant_id"), "dataset_upload", ["tenant_id"], unique=False
    )
    op.create_table(
        "historical_ticket",
        sa.Column("upload_id", sa.UUID(), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=True),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("department_id", sa.UUID(), nullable=True),
        sa.Column("raw_department", sa.Text(), nullable=True),
        sa.Column("priority", sa.String(length=2), nullable=True),
        sa.Column("channel", sa.String(length=60), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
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
            "priority IN ('P1', 'P2', 'P3', 'P4')", name=op.f("ck_historical_ticket_priority")
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["department.id"],
            name=op.f("fk_historical_ticket_department_id_department"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_historical_ticket_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["upload_id"],
            ["dataset_upload.id"],
            name=op.f("fk_historical_ticket_upload_id_dataset_upload"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_historical_ticket")),
    )
    op.create_index(
        "ix_historical_ticket_tenant_department",
        "historical_ticket",
        ["tenant_id", "department_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_historical_ticket_tenant_id"), "historical_ticket", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_historical_ticket_tenant_upload",
        "historical_ticket",
        ["tenant_id", "upload_id"],
        unique=False,
    )
    op.create_table(
        "onboarding_state",
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("current_step", sa.String(length=20), nullable=False),
        sa.Column("completed_steps", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("used_starter_template", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("starter_template_key", sa.String(length=40), nullable=True),
        sa.Column("active_upload_id", sa.UUID(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["active_upload_id"],
            ["dataset_upload.id"],
            name=op.f("fk_onboarding_state_active_upload_id_dataset_upload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_onboarding_state_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_onboarding_state")),
    )
    op.create_foreign_key(
        op.f("fk_user_department_id_department"),
        "user",
        "department",
        ["department_id"],
        ["id"],
        ondelete="SET NULL",
    )
    for table in TENANT_TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)


TENANT_TABLES = [
    "department",
    "department_alias",
    "business_hours",
    "sla_policy",
    "dataset_upload",
    "historical_ticket",
    "onboarding_state",
]


def downgrade() -> None:
    for table in TENANT_TABLES:
        for statement in disable_tenant_rls(table):
            op.execute(statement)
    op.drop_constraint(op.f("fk_user_department_id_department"), "user", type_="foreignkey")
    op.drop_table("onboarding_state")
    op.drop_index("ix_historical_ticket_tenant_upload", table_name="historical_ticket")
    op.drop_index(op.f("ix_historical_ticket_tenant_id"), table_name="historical_ticket")
    op.drop_index("ix_historical_ticket_tenant_department", table_name="historical_ticket")
    op.drop_table("historical_ticket")
    op.drop_index(op.f("ix_dataset_upload_tenant_id"), table_name="dataset_upload")
    op.drop_table("dataset_upload")
    op.drop_index(op.f("ix_department_alias_tenant_id"), table_name="department_alias")
    op.drop_index(op.f("ix_department_alias_department_id"), table_name="department_alias")
    op.drop_table("department_alias")
    op.drop_index(
        "uq_business_hours_tenant_default",
        table_name="business_hours",
        postgresql_where=sa.text("department_id IS NULL"),
    )
    op.drop_index(op.f("ix_business_hours_tenant_id"), table_name="business_hours")
    op.drop_table("business_hours")
    op.drop_index(op.f("ix_sla_policy_tenant_id"), table_name="sla_policy")
    op.drop_table("sla_policy")
    op.drop_index(op.f("ix_department_tenant_id"), table_name="department")
    op.drop_table("department")
