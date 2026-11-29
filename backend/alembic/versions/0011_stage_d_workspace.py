"""Stage D M10: agent queue and workspace.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings
from app.core.rls import disable_tenant_rls, enable_tenant_rls

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "closure_code",
    "feedback_label",
    "saved_view",
    "macro",
    "agent_presence",
    "ticket_link",
    "staff_notification",
    "staff_notification_preference",
)
CLOSURE_CODES = (
    "Fixed by agent",
    "Customer guided",
    "Workaround provided",
    "Known issue",
    "Duplicate",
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


def upgrade() -> None:
    op.add_column(
        "department",
        sa.Column("round_robin_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_table(
        "closure_code",
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_base(),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name"),
    )
    op.add_column("ticket", sa.Column("closure_code_id", sa.UUID(), nullable=True))
    op.add_column("ticket", sa.Column("resolution_note", sa.Text(), nullable=True))
    op.add_column("ticket", sa.Column("revision", sa.Integer(), server_default="1", nullable=False))
    op.create_foreign_key(
        "fk_ticket_closure_code_id_closure_code",
        "ticket",
        "closure_code",
        ["closure_code_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_ticket_queue",
        "ticket",
        ["tenant_id", "department_id", "status", "priority", "updated_at"],
    )
    op.execute(
        "CREATE INDEX ix_ticket_search ON ticket USING gin "
        "(to_tsvector('english', coalesce(subject, '') || ' ' || coalesce(description, '')))"
    )
    op.drop_constraint(op.f("ck_ticket_event_type"), "ticket_event", type_="check")
    op.create_check_constraint(
        op.f("ck_ticket_event_type"),
        "ticket_event",
        "type IN ('created','status','assigned','routed','priority','comment','attachment','reviewed','linked','merged','macro')",
    )
    op.create_table(
        "feedback_label",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("prediction_id", sa.UUID(), nullable=True),
        sa.Column("task", sa.String(20), nullable=False),
        sa.Column("predicted_label", sa.String(100), nullable=False),
        sa.Column("correct_label", sa.String(100), nullable=False),
        sa.Column("source", sa.String(24), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        *_base(),
        sa.CheckConstraint("task IN ('department','priority')", name="task"),
        sa.CheckConstraint(
            "source IN ('reroute','priority_change','triage_assign','review')", name="source"
        ),
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["prediction_id"], ["prediction.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_feedback_label_tenant_ticket", "feedback_label", ["tenant_id", "ticket_id", "at"]
    )
    op.create_table(
        "saved_view",
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("filters", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("sort", sa.String(30), server_default="first_reply_due", nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        *_base(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_saved_view_personal_name",
        "saved_view",
        ["tenant_id", "user_id", "name"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_saved_view_shared_name",
        "saved_view",
        ["tenant_id", "name"],
        unique=True,
        postgresql_where=sa.text("user_id IS NULL"),
    )
    op.create_index(
        "uq_saved_view_personal_default",
        "saved_view",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("is_default AND user_id IS NOT NULL"),
    )
    op.create_table(
        "macro",
        sa.Column("department_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("body_md", sa.Text(), nullable=False),
        sa.Column("actions", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("usage_count", sa.Integer(), server_default="0", nullable=False),
        *_base(),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "agent_presence",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(10), server_default="offline", nullable=False),
        sa.Column("capacity", sa.Integer(), server_default="10", nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_assigned_at", sa.DateTime(timezone=True), nullable=True),
        *_base(),
        sa.CheckConstraint("status IN ('online','away','offline')", name="status"),
        sa.CheckConstraint("capacity BETWEEN 1 AND 100", name="capacity"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "user_id"),
    )
    op.create_table(
        "ticket_link",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("linked_ticket_id", sa.UUID(), nullable=False),
        sa.Column("type", sa.String(12), nullable=False),
        *_base(),
        sa.CheckConstraint("type IN ('duplicate','related')", name="type"),
        sa.CheckConstraint("ticket_id <> linked_ticket_id", name="different_tickets"),
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["linked_ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "ticket_id", "linked_ticket_id", "type"),
    )
    op.create_index("ix_ticket_link_ticket_id", "ticket_link", ["ticket_id"])
    op.create_index("ix_ticket_link_linked_ticket_id", "ticket_link", ["linked_ticket_id"])
    op.create_table(
        "staff_notification",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column("ticket_id", sa.UUID(), nullable=True),
        sa.Column("payload", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        *_base(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ticket_id"], ["ticket.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_staff_notification_user_unread", "staff_notification", ["user_id", "read_at"]
    )
    op.create_table(
        "staff_notification_preference",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("assignment_email", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("customer_reply_email", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("mention_email", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("escalation_email", sa.Boolean(), server_default=sa.true(), nullable=False),
        *_base(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "user_id"),
    )
    for table in TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)
        op.execute(
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON "{table}" TO "{get_settings().app_db_role}"'
        )

    op.execute(
        sa.text(
            "INSERT INTO closure_code (tenant_id, name) SELECT t.id, x.name FROM tenant t CROSS JOIN unnest(CAST(:names AS text[])) AS x(name) ON CONFLICT DO NOTHING"
        ).bindparams(names=list(CLOSURE_CODES))
    )
    op.execute(
        "INSERT INTO role (tenant_id, name) SELECT id, 'lead' FROM tenant ON CONFLICT DO NOTHING"
    )
    op.execute(
        "INSERT INTO role_permission (tenant_id, role_id, permission_id) SELECT r.tenant_id, r.id, p.id FROM role r CROSS JOIN permission p WHERE r.name = 'lead' AND p.code = ANY(ARRAY['tenant:read','team:read','onboarding:read','issue_tree:read','kb:read','ticket:read','ticket:write']) ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_permission WHERE role_id IN (SELECT id FROM role WHERE name = 'lead')"
    )
    op.execute("DELETE FROM role WHERE name = 'lead'")
    for table in reversed(TABLES):
        for statement in disable_tenant_rls(table):
            op.execute(statement)
        op.drop_table(table)
    op.drop_index("ix_ticket_queue", table_name="ticket")
    op.drop_index("ix_ticket_search", table_name="ticket")
    op.drop_constraint("fk_ticket_closure_code_id_closure_code", "ticket", type_="foreignkey")
    op.drop_column("ticket", "revision")
    op.drop_column("ticket", "resolution_note")
    op.drop_column("ticket", "closure_code_id")
    op.drop_constraint(op.f("ck_ticket_event_type"), "ticket_event", type_="check")
    op.create_check_constraint(
        op.f("ck_ticket_event_type"),
        "ticket_event",
        "type IN ('created','status','assigned','routed','priority','comment','attachment')",
    )
    op.drop_column("department", "round_robin_enabled")
