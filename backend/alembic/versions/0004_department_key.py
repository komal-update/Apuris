"""Store each ticket's normalised department key, computed in Python at import time.

Alias matching used to re-normalise raw_department in SQL (lower/regexp_replace),
which disagrees with Python's casefold() and str.split() for some values (ß, NBSP), so
those tickets were never assigned. Existing rows get the old SQL approximation here;
the next import of an upload recomputes its keys in Python.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("historical_ticket", sa.Column("department_key", sa.Text(), nullable=True))
    # Runs as the table owner, so RLS (enabled, not forced) doesn't hide rows.
    op.execute(
        "UPDATE historical_ticket SET department_key = "
        "lower(regexp_replace(btrim(raw_department), '\\s+', ' ', 'g')) "
        "WHERE raw_department IS NOT NULL"
    )
    op.create_index(
        "ix_historical_ticket_tenant_department_key",
        "historical_ticket",
        ["tenant_id", "department_key"],
    )
    # Case folding can lengthen a value (ß -> ss), so 200 characters isn't a safe cap.
    op.alter_column("department_alias", "raw_value", type_=sa.Text(), existing_nullable=False)


def downgrade() -> None:
    op.alter_column(
        "department_alias", "raw_value", type_=sa.String(length=200), existing_nullable=False
    )
    op.drop_index("ix_historical_ticket_tenant_department_key", table_name="historical_ticket")
    op.drop_column("historical_ticket", "department_key")
