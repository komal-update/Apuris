"""DDL helpers for PostgreSQL row-level security, used by migrations (ADR 0006).

Policies compare a table's tenant column with `apuris_current_tenant()`, which reads the
transaction-local `app.tenant_id` setting (set by app.core.tenancy). When the setting
is missing or empty the function returns NULL and every comparison is false, so a
connection with no tenant context sees and writes nothing.

RLS is ENABLED, not FORCED: the owner role (migrations, the SECURITY DEFINER lookups
below) is exempt, while the runtime app role, which is neither owner nor BYPASSRLS, is
always subject to it.
"""

CURRENT_TENANT_FN = """
CREATE OR REPLACE FUNCTION apuris_current_tenant() RETURNS uuid
LANGUAGE sql STABLE PARALLEL SAFE AS $$
  SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid
$$;
"""

DROP_CURRENT_TENANT_FN = "DROP FUNCTION IF EXISTS apuris_current_tenant()"


def enable_tenant_rls(table: str, column: str = "tenant_id") -> list[str]:
    return [
        f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY',
        f'CREATE POLICY tenant_isolation ON "{table}" '
        f"USING ({column} = apuris_current_tenant()) "
        f"WITH CHECK ({column} = apuris_current_tenant())",
    ]


def disable_tenant_rls(table: str) -> list[str]:
    return [
        f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"',
        f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY',
    ]
