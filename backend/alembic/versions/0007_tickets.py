"""Tickets (M6): tickets, events, comments, attachments, SLA timers, the email outbox,
the append-only domain event log, the per-tenant ticket number, and ticket permissions.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29 05:39:41.125269
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings
from app.core.rls import disable_tenant_rls, enable_tenant_rls

TABLES = [
    "ticket",
    "ticket_event",
    "ticket_comment",
    "attachment",
    "sla_timer",
    "notification_outbox",
    "domain_event",
]

# Frozen copy of the permissions this revision adds, and which default roles get them.
PERMISSIONS = {
    "ticket:read": "View tickets, their conversation and attachments",
    "ticket:write": "Reply to, assign, route and change the status of tickets",
}
GRANTS = {
    "owner": list(PERMISSIONS),
    "admin": list(PERMISSIONS),
    "agent": list(PERMISSIONS),
    "viewer": ["ticket:read"],
}

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The beat process (app/beat.py) visits every active tenant; without a tenant context
# RLS hides the tenant table, so it asks this owner-run function for the IDs only.
ACTIVE_TENANTS_FN = """
CREATE OR REPLACE FUNCTION apuris_active_tenant_ids() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
  SELECT id FROM tenant WHERE status = 'active'
$$;
"""


def upgrade() -> None:
    op.create_table(
        "domain_event",
        sa.Column("type", sa.String(length=40), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
            name=op.f("fk_domain_event_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_domain_event")),
    )
    op.create_index(
        "ix_domain_event_tenant_created", "domain_event", ["tenant_id", "created_at"], unique=False
    )
    op.create_index(op.f("ix_domain_event_tenant_id"), "domain_event", ["tenant_id"], unique=False)
    op.create_table(
        "notification_outbox",
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("to", sa.String(length=320), nullable=False),
        sa.Column("template", sa.String(length=40), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("attempts", sa.SmallInteger(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("channel = 'email'", name=op.f("ck_notification_outbox_channel")),
        sa.CheckConstraint(
            "status IN ('pending', 'sent', 'failed')", name=op.f("ck_notification_outbox_status")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_notification_outbox_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notification_outbox")),
    )
    op.create_index(
        op.f("ix_notification_outbox_tenant_id"), "notification_outbox", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_notification_outbox_tenant_status",
        "notification_outbox",
        ["tenant_id", "status"],
        unique=False,
    )
    op.create_table(
        "ticket",
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("display_id", sa.String(length=20), nullable=False),
        sa.Column("customer_id", sa.UUID(), nullable=False),
        sa.Column("issue_node_id", sa.UUID(), nullable=True),
        sa.Column("department_id", sa.UUID(), nullable=True),
        sa.Column("assignee_id", sa.UUID(), nullable=True),
        sa.Column("sla_policy_id", sa.UUID(), nullable=True),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(length=2), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("routed_by", sa.String(length=10), nullable=False),
        sa.Column("routing_confidence", sa.Float(), nullable=True),
        sa.Column(
            "source_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("first_responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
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
            "channel IN ('portal', 'email', 'chat', 'api')", name=op.f("ck_ticket_channel")
        ),
        sa.CheckConstraint("priority IN ('P1', 'P2', 'P3', 'P4')", name=op.f("ck_ticket_priority")),
        sa.CheckConstraint(
            "routed_by IN ('rule', 'model', 'human')", name=op.f("ck_ticket_routed_by")
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'with_team', 'in_progress', 'waiting_on_customer', 'resolved', 'closed')",
            name=op.f("ck_ticket_status"),
        ),
        sa.ForeignKeyConstraint(
            ["assignee_id"],
            ["user.id"],
            name=op.f("fk_ticket_assignee_id_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_ticket_customer_id_customer"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["department.id"],
            name=op.f("fk_ticket_department_id_department"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["issue_node_id"],
            ["issue_node.id"],
            name=op.f("fk_ticket_issue_node_id_issue_node"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["sla_policy_id"],
            ["sla_policy.id"],
            name=op.f("fk_ticket_sla_policy_id_sla_policy"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_ticket_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_ticket_tenant_id_number")),
    )
    op.create_index(
        "ix_ticket_tenant_customer", "ticket", ["tenant_id", "customer_id"], unique=False
    )
    op.create_index(op.f("ix_ticket_tenant_id"), "ticket", ["tenant_id"], unique=False)
    op.create_index("ix_ticket_tenant_status", "ticket", ["tenant_id", "status"], unique=False)
    op.create_table(
        "sla_timer",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("met_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("breached", sa.Boolean(), server_default="false", nullable=False),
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
            "kind IN ('first_response', 'resolution')", name=op.f("ck_sla_timer_kind")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_sla_timer_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_sla_timer_ticket_id_ticket"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sla_timer")),
        sa.UniqueConstraint("ticket_id", "kind", name=op.f("uq_sla_timer_ticket_id_kind")),
    )
    op.create_index(op.f("ix_sla_timer_tenant_id"), "sla_timer", ["tenant_id"], unique=False)
    op.create_table(
        "ticket_comment",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("author_type", sa.String(length=10), nullable=False),
        sa.Column("author_id", sa.UUID(), nullable=True),
        sa.Column("body_md", sa.Text(), nullable=False),
        sa.Column("is_internal", sa.Boolean(), server_default="false", nullable=False),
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
            "author_type IN ('customer', 'user', 'system')",
            name=op.f("ck_ticket_comment_author_type"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_ticket_comment_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_ticket_comment_ticket_id_ticket"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_comment")),
    )
    op.create_index(
        op.f("ix_ticket_comment_tenant_id"), "ticket_comment", ["tenant_id"], unique=False
    )
    op.create_index(
        op.f("ix_ticket_comment_ticket_id"), "ticket_comment", ["ticket_id"], unique=False
    )
    op.create_table(
        "ticket_event",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("from_value", sa.Text(), nullable=True),
        sa.Column("to_value", sa.Text(), nullable=True),
        sa.Column("actor_type", sa.String(length=10), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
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
        sa.CheckConstraint(
            "actor_type IN ('customer', 'user', 'system')", name=op.f("ck_ticket_event_actor_type")
        ),
        sa.CheckConstraint(
            "type IN ('created', 'status', 'assigned', 'routed', 'priority', 'comment', 'attachment')",
            name=op.f("ck_ticket_event_type"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_ticket_event_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_ticket_event_ticket_id_ticket"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_event")),
    )
    op.create_index(op.f("ix_ticket_event_tenant_id"), "ticket_event", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_ticket_event_ticket_id"), "ticket_event", ["ticket_id"], unique=False)
    op.create_table(
        "attachment",
        sa.Column("ticket_id", sa.UUID(), nullable=False),
        sa.Column("comment_id", sa.UUID(), nullable=True),
        sa.Column("file_key", sa.String(length=500), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("uploaded_by_type", sa.String(length=10), nullable=False),
        sa.Column("uploaded_by_id", sa.UUID(), nullable=True),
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
            ["comment_id"],
            ["ticket_comment.id"],
            name=op.f("fk_attachment_comment_id_ticket_comment"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenant.id"],
            name=op.f("fk_attachment_tenant_id_tenant"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["ticket.id"],
            name=op.f("fk_attachment_ticket_id_ticket"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attachment")),
        sa.UniqueConstraint("file_key", name=op.f("uq_attachment_file_key")),
    )
    op.create_index(op.f("ix_attachment_tenant_id"), "attachment", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_attachment_ticket_id"), "attachment", ["ticket_id"], unique=False)
    op.add_column("tenant", sa.Column("ticket_prefix", sa.String(length=6), nullable=True))
    op.add_column(
        "tenant", sa.Column("ticket_seq", sa.Integer(), server_default="1000", nullable=False)
    )
    for table in TABLES:
        for statement in enable_tenant_rls(table):
            op.execute(statement)
    role = get_settings().app_db_role
    op.execute(f'REVOKE UPDATE, DELETE ON "domain_event" FROM "{role}"')
    op.execute(ACTIVE_TENANTS_FN)
    op.execute("REVOKE ALL ON FUNCTION apuris_active_tenant_ids() FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION apuris_active_tenant_ids() TO "{role}"')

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
    op.execute("DROP FUNCTION IF EXISTS apuris_active_tenant_ids()")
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
    op.drop_column("tenant", "ticket_seq")
    op.drop_column("tenant", "ticket_prefix")
    op.drop_index(op.f("ix_attachment_ticket_id"), table_name="attachment")
    op.drop_index(op.f("ix_attachment_tenant_id"), table_name="attachment")
    op.drop_table("attachment")
    op.drop_index(op.f("ix_ticket_event_ticket_id"), table_name="ticket_event")
    op.drop_index(op.f("ix_ticket_event_tenant_id"), table_name="ticket_event")
    op.drop_table("ticket_event")
    op.drop_index(op.f("ix_ticket_comment_ticket_id"), table_name="ticket_comment")
    op.drop_index(op.f("ix_ticket_comment_tenant_id"), table_name="ticket_comment")
    op.drop_table("ticket_comment")
    op.drop_index(op.f("ix_sla_timer_tenant_id"), table_name="sla_timer")
    op.drop_table("sla_timer")
    op.drop_index("ix_ticket_tenant_status", table_name="ticket")
    op.drop_index(op.f("ix_ticket_tenant_id"), table_name="ticket")
    op.drop_index("ix_ticket_tenant_customer", table_name="ticket")
    op.drop_table("ticket")
    op.drop_index("ix_notification_outbox_tenant_status", table_name="notification_outbox")
    op.drop_index(op.f("ix_notification_outbox_tenant_id"), table_name="notification_outbox")
    op.drop_table("notification_outbox")
    op.drop_index(op.f("ix_domain_event_tenant_id"), table_name="domain_event")
    op.drop_index("ix_domain_event_tenant_created", table_name="domain_event")
    op.drop_table("domain_event")
