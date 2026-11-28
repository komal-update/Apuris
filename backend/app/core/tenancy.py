"""Tenant isolation, layer (a): scope every ORM query to the caller's tenant.

Layer (b) is PostgreSQL row-level security (see the 0002 migration and ADR 0006). The
two layers share one source of truth, the tenant ID stored in `session.info`:

* `after_begin` runs `set_config('app.tenant_id', …, true)` at the start of every
  transaction, which is what the RLS policies read. It is transaction-local, so a
  pooled connection never carries one tenant's ID into another request.
* `do_orm_execute` adds `WHERE tenant_id = :tid` to every ORM SELECT, UPDATE and
  DELETE on a tenant-scoped model, so a forgotten filter in a service still cannot
  return another tenant's rows.

Both hooks are registered on the base `Session` class, so they apply to the async API
sessions and to the synchronous sessions RQ jobs use.
"""

import uuid
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, SessionTransaction, with_loader_criteria

from app.models.base import TenantScoped
from app.models.identity import Tenant

TENANT_KEY = "tenant_id"
_SET_TENANT = text("SELECT set_config('app.tenant_id', :tid, true)")


def current_tenant(session: Session | AsyncSession) -> uuid.UUID | None:
    value = session.info.get(TENANT_KEY)
    return value if isinstance(value, uuid.UUID) else None


async def bind_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Scope this session to one tenant for the rest of its life."""
    existing = current_tenant(session)
    if existing is not None and existing != tenant_id:
        raise RuntimeError("A session cannot switch tenants")
    session.info[TENANT_KEY] = tenant_id
    if session.in_transaction():
        await session.execute(_SET_TENANT, {"tid": str(tenant_id)})


def bind_tenant_sync(session: Session, tenant_id: uuid.UUID) -> None:
    existing = current_tenant(session)
    if existing is not None and existing != tenant_id:
        raise RuntimeError("A session cannot switch tenants")
    session.info[TENANT_KEY] = tenant_id
    if session.in_transaction():
        session.execute(_SET_TENANT, {"tid": str(tenant_id)})


@event.listens_for(Session, "after_begin")
def _set_rls_tenant(session: Session, _tx: SessionTransaction, connection: Any) -> None:
    tenant_id = current_tenant(session)
    if tenant_id is not None:
        connection.execute(_SET_TENANT, {"tid": str(tenant_id)})


@event.listens_for(Session, "do_orm_execute")
def _scope_orm_queries(state: ORMExecuteState) -> None:
    tenant_id = current_tenant(state.session)
    if tenant_id is None:
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    if state.is_column_load or state.is_relationship_load:
        return
    state.statement = state.statement.options(
        with_loader_criteria(
            TenantScoped,
            lambda cls: cls.tenant_id == tenant_id,
            include_aliases=True,
        ),
        with_loader_criteria(Tenant, Tenant.id == tenant_id, include_aliases=True),
    )
