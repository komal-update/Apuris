"""ML routing registry and per-tenant classifier configuration

Revision ID: 0010
Revises: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings
from app.core.rls import disable_tenant_rls

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rls(table: str, global_rows: bool = False) -> None:
    op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    if global_rows:
        op.execute(
            f'CREATE POLICY tenant_isolation ON "{table}" '
            "USING (tenant_id IS NULL OR tenant_id = apuris_current_tenant()) "
            "WITH CHECK (tenant_id IS NULL OR tenant_id = apuris_current_tenant())"
        )
    else:
        op.execute(
            f'CREATE POLICY tenant_isolation ON "{table}" '
            "USING (tenant_id = apuris_current_tenant()) "
            "WITH CHECK (tenant_id = apuris_current_tenant())"
        )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {get_settings().app_db_role}")


def upgrade() -> None:
    op.drop_constraint(op.f("ck_ticket_routed_by"), "ticket", type_="check")
    op.alter_column(
        "ticket", "routed_by", type_=sa.String(length=24), existing_type=sa.String(length=10)
    )
    op.create_check_constraint(
        op.f("ck_ticket_routed_by"),
        "ticket",
        "routed_by IN ('rule', 'model', 'model_low_confidence', 'human')",
    )
    op.create_table(
        "ml_model",
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("task", sa.String(length=20), nullable=False),
        sa.Column("strategy", sa.String(length=30), nullable=False),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ml_model_tenant_id", "ml_model", ["tenant_id"])
    op.create_index(
        "uq_ml_model_tenant_task",
        "ml_model",
        ["tenant_id", "task"],
        unique=True,
        postgresql_where=sa.text("tenant_id IS NOT NULL"),
    )
    op.create_index(
        "uq_ml_model_global_task",
        "ml_model",
        ["task"],
        unique=True,
        postgresql_where=sa.text("tenant_id IS NULL"),
    )
    op.create_table(
        "model_version",
        sa.Column("model_id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("artifact_uri", sa.String(length=500), nullable=True),
        sa.Column(
            "metrics", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "data_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("is_live", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "trained_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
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
        sa.ForeignKeyConstraint(["model_id"], ["ml_model.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_version_tenant_id", "model_version", ["tenant_id"])
    op.create_index(
        "uq_model_version_live",
        "model_version",
        ["model_id"],
        unique=True,
        postgresql_where=sa.text("is_live"),
    )
    op.create_table(
        "ml_routing_config",
        sa.Column(
            "classifier_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("confidence_threshold", sa.Float(), server_default="0.60", nullable=False),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id"),
    )
    op.create_index("ix_ml_routing_config_tenant_id", "ml_routing_config", ["tenant_id"])
    op.create_table(
        "prediction",
        sa.Column("ticket_id", sa.UUID(), nullable=True),
        sa.Column("model_version_id", sa.UUID(), nullable=True),
        sa.Column("task", sa.String(length=20), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column(
            "explanation",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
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
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_version.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("task IN ('department', 'priority')", name="task"),
    )
    op.create_index("ix_prediction_tenant_id", "prediction", ["tenant_id"])
    op.create_index("ix_prediction_tenant_ticket", "prediction", ["tenant_id", "ticket_id"])
    _rls("ml_model", global_rows=True)
    _rls("model_version", global_rows=True)
    _rls("ml_routing_config")
    _rls("prediction")


def downgrade() -> None:
    for table in ("prediction", "ml_routing_config", "model_version", "ml_model"):
        for statement in disable_tenant_rls(table):
            op.execute(statement)
    op.drop_table("prediction")
    op.drop_table("ml_routing_config")
    op.drop_table("model_version")
    op.drop_table("ml_model")
    op.drop_constraint(op.f("ck_ticket_routed_by"), "ticket", type_="check")
    op.alter_column(
        "ticket", "routed_by", type_=sa.String(length=10), existing_type=sa.String(length=24)
    )
    op.create_check_constraint(
        op.f("ck_ticket_routed_by"), "ticket", "routed_by IN ('rule', 'model', 'human')"
    )
