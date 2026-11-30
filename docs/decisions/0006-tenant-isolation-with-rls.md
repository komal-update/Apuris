# 0006: Tenant isolation with application scoping and row-level security

**Status:** Accepted, 2026-11-28

## Context
Every tenant-owned row must be invisible to other tenants, even if a service forgets a
`WHERE tenant_id = …`, and even for raw SQL. The brief asks for two independent layers.

## Decision
1. **Application layer** (`app/core/tenancy.py`). Authentication binds the request's
   database session to one tenant (`session.info["tenant_id"]`). A `do_orm_execute`
   hook adds `with_loader_criteria(TenantScoped, tenant_id == :tid)` to every ORM
   SELECT/UPDATE/DELETE, and to `tenant.id` for the tenant table. A session can't be
   re-bound to a different tenant.
2. **Database layer** (migration 0002, `app/core/rls.py`). Every tenant-owned table has
   RLS enabled and one policy:
   `tenant_id = apuris_current_tenant()` for both `USING` and `WITH CHECK`, where
   `apuris_current_tenant()` reads `NULLIF(current_setting('app.tenant_id', true), '')::uuid`.
   An `after_begin` session hook runs `set_config('app.tenant_id', …, true)` at the
   start of every transaction. It is transaction-local, so pooled connections never
   carry a tenant across requests, and a connection with no context sees nothing.
3. The API and worker connect as `apuris_app`, which owns no tables and has
   `NOBYPASSRLS`. RLS is *enabled* but not *forced*, so the owner role (migrations and
   two narrow `SECURITY DEFINER` functions) is exempt.
4. Before a tenant context exists (login, portal branding), the slug is resolved by
   `apuris_tenant_by_slug(text)`, a `SECURITY DEFINER` function that returns only
   public fields. Every other lookup happens after binding.
5. Tokens that arrive without a tenant context (refresh cookies, invitation links) are
   `<tenant_id>.<id>.<secret>`, so the server binds the tenant first and then looks the
   record up under RLS. A forged tenant ID just finds nothing.
6. Users are unique per `(tenant_id, email)`, so the console login form asks for the
   workspace (slug) and remembers it in the browser.
7. `audit_log` is append-only for the app role (UPDATE and DELETE revoked). The global
   `permission` catalogue is read-only at runtime.

## Consequences
- `tests/isolation/` creates two tenants and checks every endpoint that takes an ID,
  then repeats reads, updates, deletes and inserts as raw SQL under `apuris_app`. It
  also fails if a new table appears without being added to the suite.
- New tenant-owned tables must use the `TenantScoped` mixin and call
  `enable_tenant_rls()` in their migration.
- Background jobs bind the same way (`bind_tenant_sync`) from the job's `tenant_id`.
- Cross-tenant admin tooling, if ever needed, must use a separate role on purpose.
