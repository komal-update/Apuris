"""Stage D M12: KPI rollups, definitions and alerts.

Revision ID: 0013
Revises: 0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings
from app.core.rls import disable_tenant_rls, enable_tenant_rls

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | None = None

TENANT_TABLES = ("kpi_snapshot_hourly", "kpi_snapshot_daily", "alert_rule", "kpi_alert")
KPI_DEFINITIONS = (
    (
        "tickets_created",
        "Tickets created",
        "count",
        "Tickets created in the selected period.",
        "Count ticket created events by creation time.",
    ),
    (
        "backlog",
        "Backlog",
        "count",
        "Tickets still open at the end of the period.",
        "Created tickets minus resolved tickets; reopened tickets add to backlog.",
    ),
    (
        "first_reply_median",
        "Median first reply",
        "business minutes",
        "Median business minutes to first public reply.",
        "Median of first reply duration histogram.",
    ),
    (
        "first_reply_p90",
        "First reply p90",
        "business minutes",
        "90th percentile business minutes to first reply.",
        "P90 of first reply duration histogram.",
    ),
    (
        "resolution_median",
        "Median resolution time",
        "business minutes",
        "Median business minutes to resolution.",
        "Median of resolution duration histogram.",
    ),
    (
        "resolution_p90",
        "Resolution p90",
        "business minutes",
        "P90 business minutes to resolution.",
        "P90 of resolution duration histogram.",
    ),
    (
        "first_reply_sla_met",
        "First reply SLA met",
        "percent",
        "Share of first replies met within SLA.",
        "Met first reply timers divided by met plus breached first reply timers.",
    ),
    (
        "resolution_sla_met",
        "Resolution SLA met",
        "percent",
        "Share of resolutions met within SLA.",
        "Met resolution timers divided by met plus breached resolution timers.",
    ),
    (
        "sla_breaches",
        "SLA breaches",
        "count",
        "First reply and resolution breaches.",
        "Sum first reply and resolution breached timers.",
    ),
    (
        "reopened",
        "Reopened tickets",
        "percent",
        "Share of resolved tickets reopened.",
        "Reopen events divided by resolved tickets.",
    ),
    (
        "csat_average",
        "CSAT average",
        "score",
        "Average customer satisfaction score.",
        "Sum rating scores divided by response count.",
    ),
    (
        "csat_response_rate",
        "CSAT response rate",
        "percent",
        "Share of resolved tickets with a CSAT response.",
        "CSAT responses divided by resolved tickets.",
    ),
    (
        "chat_deflection_rate",
        "Chat deflection",
        "percent",
        "Share of issue chats solved without a ticket.",
        "Self-solved sessions divided by sessions with an issue.",
    ),
    (
        "chats_abandoned",
        "Chats abandoned",
        "percent",
        "Share of sessions abandoned.",
        "Abandoned chat sessions divided by all sessions.",
    ),
    (
        "ai_routing_accuracy",
        "AI routing accuracy",
        "percent",
        "Share of model-routed tickets not rerouted.",
        "1 minus rerouted model predictions divided by model-routed tickets.",
    ),
    (
        "triage_rate",
        "Triage rate",
        "percent",
        "Share of tickets sent to triage.",
        "Triage tickets divided by all tickets.",
    ),
    (
        "tickets_per_agent",
        "Tickets per agent",
        "count",
        "Tickets created per active agent.",
        "Tickets created divided by active staff count.",
    ),
)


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


def _rollup_columns() -> list[sa.Column]:
    return [
        sa.Column("bucket_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dimension_key", sa.String(500), nullable=False),
        sa.Column("dimensions", postgresql.JSONB(), server_default="{}", nullable=False),
        *[
            sa.Column(name, sa.Integer(), server_default="0", nullable=False)
            for name in (
                "ticket_created",
                "backlog_delta",
                "first_reply_met",
                "first_reply_breached",
                "resolution_met",
                "resolution_breached",
                "resolved_count",
                "reopened",
                "csat_sum",
                "csat_count",
                "chat_sessions",
                "chat_self_solved",
                "chat_abandoned",
                "model_routed",
                "rerouted",
                "triage",
                "assigned",
            )
        ],
        sa.Column("first_reply_histogram", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("resolution_histogram", postgresql.JSONB(), server_default="{}", nullable=False),
    ]


def _create_rollup(name: str) -> None:
    op.create_table(
        name,
        *_rollup_columns(),
        *_base(),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "bucket_at", "dimension_key"),
    )
    op.create_index(f"ix_{name}_tenant_bucket", name, ["tenant_id", "bucket_at"])
    op.create_index(f"ix_{name}_tenant_id", name, ["tenant_id"])


def upgrade() -> None:
    op.drop_constraint(op.f("ck_notification_outbox_channel"), "notification_outbox", type_="check")
    op.create_check_constraint(
        op.f("ck_notification_outbox_channel"),
        "notification_outbox",
        "channel IN ('email', 'slack')",
    )
    op.add_column(
        "ticket", sa.Column("first_response_business_minutes", sa.Integer(), nullable=True)
    )
    op.add_column("ticket", sa.Column("resolution_business_minutes", sa.Integer(), nullable=True))
    op.create_table(
        "kpi_definition",
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("unit", sa.String(30), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("formula_notes", sa.Text(), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.get_bind().execute(
        sa.text(
            "INSERT INTO kpi_definition (code,name,unit,description,formula_notes) VALUES (:code,:name,:unit,:description,:formula_notes)"
        ),
        [
            {
                "code": code,
                "name": name,
                "unit": unit,
                "description": description,
                "formula_notes": notes,
            }
            for code, name, unit, description, notes in KPI_DEFINITIONS
        ],
    )
    _create_rollup("kpi_snapshot_hourly")
    _create_rollup("kpi_snapshot_daily")
    op.create_table(
        "alert_rule",
        sa.Column("kpi_code", sa.String(50), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("scope", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("condition", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("channels", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("recipients", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_base(),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_rule_tenant_active", "alert_rule", ["tenant_id", "is_active"])
    op.create_table(
        "kpi_alert",
        sa.Column("rule_id", sa.UUID(), nullable=False),
        sa.Column("kpi_code", sa.String(50), nullable=False),
        sa.Column("period_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *_base(),
        sa.ForeignKeyConstraint(["rule_id"], ["alert_rule.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "rule_id", "period_at"),
    )
    op.create_index("ix_kpi_alert_tenant_period", "kpi_alert", ["tenant_id", "period_at"])
    for table in TENANT_TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)
        op.execute(
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO "{get_settings().app_db_role}"'
        )
    op.execute(f'GRANT SELECT ON "kpi_definition" TO "{get_settings().app_db_role}"')


def downgrade() -> None:
    op.execute(f'REVOKE SELECT ON "kpi_definition" FROM "{get_settings().app_db_role}"')
    op.drop_table("kpi_definition")
    for table in reversed(TENANT_TABLES):
        for statement in disable_tenant_rls(table):
            op.execute(statement)
        op.drop_table(table)
    op.drop_column("ticket", "resolution_business_minutes")
    op.drop_column("ticket", "first_response_business_minutes")
    op.drop_constraint(op.f("ck_notification_outbox_channel"), "notification_outbox", type_="check")
    op.create_check_constraint(
        op.f("ck_notification_outbox_channel"), "notification_outbox", "channel = 'email'"
    )
