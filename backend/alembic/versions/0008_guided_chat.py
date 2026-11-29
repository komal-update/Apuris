"""guided chat

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29 06:52:07.392385
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.rls import disable_tenant_rls, enable_tenant_rls

TABLES = (
    "chat_settings",
    "chat_session",
    "chat_message",
    "nav_step",
    "bot_attempt",
    "ticket_draft",
)

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_settings",
        sa.Column("widget_key", sa.String(), nullable=False),
        sa.Column("allowed_origins", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("identity_public_key", sa.String(), nullable=True),
        sa.Column("retain_original", sa.Boolean(), nullable=False),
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
            name=op.f("fk_chat_settings_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_settings")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_chat_settings_tenant_id")),
        sa.UniqueConstraint("widget_key", name=op.f("uq_chat_settings_widget_key")),
    )
    op.create_index(
        op.f("ix_chat_settings_tenant_id"), "chat_settings", ["tenant_id"], unique=False
    )
    op.create_table(
        "chat_session",
        sa.Column("customer_id", sa.UUID(), nullable=True),
        sa.Column("anonymous_id", sa.Uuid(), nullable=True),
        sa.Column("resume_digest", sa.String(), nullable=True),
        sa.Column("channel", sa.String(), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("issue_node_id", sa.UUID(), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("ticket_id", sa.UUID(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_activity_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("clarified", sa.Boolean(), nullable=False),
        sa.Column("helpful", sa.Boolean(), nullable=True),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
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
        sa.CheckConstraint("channel IN ('portal', 'widget')", name=op.f("ck_chat_session_channel")),
        sa.CheckConstraint(
            "outcome IN ('self_solved','ticket','abandoned')",
            name=op.f("ck_chat_session_outcome"),
        ),
        sa.CheckConstraint(
            "state IN ('GREETING','MATCHING','CLARIFY','STEPS','DRAFT','SENT','SOLVED','ABANDONED')",
            name=op.f("ck_chat_session_state"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_chat_session_customer_id_customer"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["issue_node_id"],
            ["issue_node.id"],
            name=op.f("fk_chat_session_issue_node_id_issue_node"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_chat_session_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_chat_session_ticket_id_ticket"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_session")),
        sa.UniqueConstraint("ticket_id", name=op.f("uq_chat_session_ticket_id")),
    )
    op.create_index(
        "ix_chat_session_idle",
        "chat_session",
        ["tenant_id", "last_activity_at"],
        unique=False,
    )
    op.create_index(op.f("ix_chat_session_tenant_id"), "chat_session", ["tenant_id"], unique=False)
    op.create_table(
        "bot_attempt",
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("resolution_step_id", sa.UUID(), nullable=True),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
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
            "outcome IN ('helped','not_helped','no_answer')",
            name=op.f("ck_bot_attempt_outcome"),
        ),
        sa.CheckConstraint("attempt_no BETWEEN 1 AND 3", name=op.f("ck_bot_attempt_number")),
        sa.ForeignKeyConstraint(
            ["resolution_step_id"],
            ["resolution_step.id"],
            name=op.f("fk_bot_attempt_resolution_step_id_resolution_step"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_session.id"],
            name=op.f("fk_bot_attempt_session_id_chat_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_bot_attempt_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bot_attempt")),
        sa.UniqueConstraint(
            "session_id",
            "attempt_no",
            name=op.f("uq_bot_attempt_session_id_attempt_no"),
        ),
    )
    op.create_index(op.f("ix_bot_attempt_tenant_id"), "bot_attempt", ["tenant_id"], unique=False)
    op.create_table(
        "chat_message",
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("sender", sa.String(), nullable=False),
        sa.Column("content_redacted", sa.String(), nullable=False),
        sa.Column("content_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("sentiment", sa.Float(), nullable=True),
        sa.Column("meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "at",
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
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "sender IN ('customer','bot','system')", name=op.f("ck_chat_message_sender")
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_session.id"],
            name=op.f("fk_chat_message_session_id_chat_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_chat_message_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_message")),
        sa.UniqueConstraint(
            "session_id", "sequence", name=op.f("uq_chat_message_session_id_sequence")
        ),
    )
    op.create_index(op.f("ix_chat_message_tenant_id"), "chat_message", ["tenant_id"], unique=False)
    op.create_table(
        "nav_step",
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("issue_node_id", sa.UUID(), nullable=False),
        sa.Column("step_no", sa.Integer(), nullable=False),
        sa.Column(
            "at",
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
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["issue_node_id"],
            ["issue_node.id"],
            name=op.f("fk_nav_step_issue_node_id_issue_node"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_session.id"],
            name=op.f("fk_nav_step_session_id_chat_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_nav_step_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_nav_step")),
        sa.UniqueConstraint("session_id", "step_no", name=op.f("uq_nav_step_session_id_step_no")),
    )
    op.create_index(op.f("ix_nav_step_tenant_id"), "nav_step", ["tenant_id"], unique=False)
    op.create_table(
        "ticket_draft",
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("bot_summary", sa.String(), nullable=False),
        sa.Column("user_summary", sa.String(), nullable=False),
        sa.Column("steps_tried", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("predicted_department_id", sa.UUID(), nullable=True),
        sa.Column("predicted_priority", sa.String(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("explanation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("attachments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False),
        sa.Column("blocking", sa.Boolean(), nullable=False),
        sa.Column("consent", sa.Boolean(), nullable=False),
        sa.Column("created_ticket_id", sa.UUID(), nullable=True),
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
            ["created_ticket_id"],
            ["ticket.id"],
            name=op.f("fk_ticket_draft_created_ticket_id_ticket"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["predicted_department_id"],
            ["department.id"],
            name=op.f("fk_ticket_draft_predicted_department_id_department"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_session.id"],
            name=op.f("fk_ticket_draft_session_id_chat_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_ticket_draft_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_draft")),
        sa.UniqueConstraint("created_ticket_id", name=op.f("uq_ticket_draft_created_ticket_id")),
        sa.UniqueConstraint("session_id", name=op.f("uq_ticket_draft_session_id")),
    )
    op.create_index(op.f("ix_ticket_draft_tenant_id"), "ticket_draft", ["tenant_id"], unique=False)
    for table in TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        for statement in disable_tenant_rls(table):
            op.execute(statement)
    op.drop_index(op.f("ix_ticket_draft_tenant_id"), table_name="ticket_draft")
    op.drop_table("ticket_draft")
    op.drop_index(op.f("ix_nav_step_tenant_id"), table_name="nav_step")
    op.drop_table("nav_step")
    op.drop_index(op.f("ix_chat_message_tenant_id"), table_name="chat_message")
    op.drop_table("chat_message")
    op.drop_index(op.f("ix_bot_attempt_tenant_id"), table_name="bot_attempt")
    op.drop_table("bot_attempt")
    op.drop_index(op.f("ix_chat_session_tenant_id"), table_name="chat_session")
    op.drop_index("ix_chat_session_idle", table_name="chat_session")
    op.drop_table("chat_session")
    op.drop_index(op.f("ix_chat_settings_tenant_id"), table_name="chat_settings")
    op.drop_table("chat_settings")
