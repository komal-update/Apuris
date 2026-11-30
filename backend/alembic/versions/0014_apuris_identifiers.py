"""Rename Relay-owned PostgreSQL functions in place.

Existing policies depend on the function objects, so PostgreSQL's ALTER FUNCTION
RENAME preserves those references and all table data.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-30
"""

from collections.abc import Sequence

from alembic import op

from app.core.config import get_settings

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rename(old: str, new: str, signature: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
          IF to_regprocedure('public.{old}({signature})') IS NOT NULL
             AND to_regprocedure('public.{new}({signature})') IS NULL THEN
            ALTER FUNCTION public.{old}({signature}) RENAME TO {new};
          END IF;
        END
        $$;
        """
    )


def upgrade() -> None:
    _rename("relay_current_tenant", "apuris_current_tenant", "")
    _rename("relay_tenant_by_slug", "apuris_tenant_by_slug", "text")
    _rename("relay_active_tenant_ids", "apuris_active_tenant_ids", "")

    role = get_settings().app_db_role
    op.execute(f'GRANT EXECUTE ON FUNCTION public.apuris_tenant_by_slug(text) TO "{role}"')
    op.execute(f'GRANT EXECUTE ON FUNCTION public.apuris_active_tenant_ids() TO "{role}"')


def downgrade() -> None:
    _rename("apuris_current_tenant", "relay_current_tenant", "")
    _rename("apuris_tenant_by_slug", "relay_tenant_by_slug", "text")
    _rename("apuris_active_tenant_ids", "relay_active_tenant_ids", "")

    role = get_settings().app_db_role
    op.execute(f'GRANT EXECUTE ON FUNCTION public.relay_tenant_by_slug(text) TO "{role}"')
    op.execute(f'GRANT EXECUTE ON FUNCTION public.relay_active_tenant_ids() TO "{role}"')
