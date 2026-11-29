"""Stage D M11: business-time SLA timers, escalation and breach risk.

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings
from app.core.rls import disable_tenant_rls, enable_tenant_rls

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None

TABLES = ("escalation_rule", "escalation", "sla_risk", "sla_snapshot")


def _base() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    op.alter_column("saved_view", "sort", server_default="risk")
    op.add_column(
        "business_hours",
        sa.Column(
            "risk_thresholds",
            postgresql.JSONB(),
            server_default='{"medium":0.4,"high":0.7}',
            nullable=False,
        ),
    )
    op.add_column("sla_timer", sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "sla_timer", sa.Column("paused_minutes", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("sla_timer", sa.Column("remaining_minutes", sa.Integer(), nullable=True))
    op.add_column("sla_timer", sa.Column("cycle", sa.Integer(), server_default="1", nullable=False))
    op.add_column("sla_timer", sa.Column("latest_risk_score_id", sa.UUID(), nullable=True))
    op.create_table(
        "escalation_rule",
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("condition", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("actions", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_base(),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name"),
    )
    op.create_index("ix_escalation_rule_tenant_id", "escalation_rule", ["tenant_id"])
    op.create_table(
        "escalation",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("rule_id", sa.UUID(), nullable=False),
        sa.Column("level", sa.Integer(), server_default="1", nullable=False),
        sa.Column("actions_taken", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *_base(),
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["escalation_rule.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ticket_id", "rule_id", "level"),
    )
    op.create_index("ix_escalation_ticket_id", "escalation", ["ticket_id"])
    op.create_index("ix_escalation_tenant_id", "escalation", ["tenant_id"])
    op.create_table(
        "sla_risk",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("timer_id", sa.UUID(), nullable=False),
        sa.Column("model_version_id", sa.UUID(), nullable=True),
        sa.Column("probability", sa.Float(), nullable=False),
        sa.Column("band", sa.String(10), nullable=False),
        sa.Column("drivers", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *_base(),
        sa.CheckConstraint("probability >= 0 AND probability <= 1", name="probability_range"),
        sa.CheckConstraint("band IN ('low','medium','high')", name="band"),
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["timer_id"], ["sla_timer.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_version.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sla_risk_ticket_at", "sla_risk", ["tenant_id", "ticket_id", "at"])
    op.create_index("ix_sla_risk_timer_at", "sla_risk", ["timer_id", "at"])
    op.create_index("ix_sla_risk_tenant_id", "sla_risk", ["tenant_id"])
    op.create_index("ix_sla_risk_ticket_id", "sla_risk", ["ticket_id"])
    op.create_table(
        "sla_snapshot",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("timer_id", sa.UUID(), nullable=False),
        sa.Column("cycle", sa.Integer(), server_default="1", nullable=False),
        sa.Column("slot_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("features", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("breached", sa.Boolean(), nullable=True),
        sa.Column("label_at", sa.DateTime(timezone=True), nullable=True),
        *_base(),
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["timer_id"], ["sla_timer.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("timer_id", "cycle", "slot_at"),
    )
    op.create_index("ix_sla_snapshot_tenant_slot", "sla_snapshot", ["tenant_id", "slot_at"])
    op.create_index("ix_sla_snapshot_tenant_id", "sla_snapshot", ["tenant_id"])
    op.create_foreign_key(
        "fk_sla_timer_latest_risk_score_id_sla_risk",
        "sla_timer",
        "sla_risk",
        ["latest_risk_score_id"],
        ["id"],
        ondelete="SET NULL",
    )
    for table in TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)
        op.execute(
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO "{get_settings().app_db_role}"'
        )


def downgrade() -> None:
    op.drop_constraint(
        "fk_sla_timer_latest_risk_score_id_sla_risk", "sla_timer", type_="foreignkey"
    )
    for table in reversed(TABLES):
        for statement in disable_tenant_rls(table):
            op.execute(statement)
        op.drop_table(table)
    op.drop_column("sla_timer", "latest_risk_score_id")
    op.drop_column("sla_timer", "remaining_minutes")
    op.drop_column("sla_timer", "cycle")
    op.drop_column("sla_timer", "paused_minutes")
    op.drop_column("sla_timer", "paused_at")
    op.drop_column("business_hours", "risk_thresholds")
    op.alter_column("saved_view", "sort", server_default="first_reply_due")
