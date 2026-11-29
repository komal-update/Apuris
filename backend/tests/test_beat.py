"""The once-a-minute beat: auto-close and outbox retries, only where there is work."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app import beat
from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.models import NotificationOutbox, Ticket
from tests.test_tickets import raise_ticket, set_status, shop  # noqa: F401 - fixture

pytestmark = pytest.mark.usefixtures("shop")


async def test_tick_closes_old_tickets_and_only_queues_tenants_with_pending_mail(
    client, shop, monkeypatch  # noqa: F811
):
    ws, _leaf, customer = shop
    ticket = await raise_ticket(client, customer)
    await set_status(ws.tenant_id, ticket["id"], "resolved", datetime.now(UTC) - timedelta(days=8))
    queued: list[str] = []

    async def fake_enqueue(func, tenant_id):
        queued.append(tenant_id)

    monkeypatch.setattr(beat, "enqueue", fake_enqueue)
    await beat.tick()
    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        status = (await db.execute(select(Ticket.status))).scalar_one()
    assert status == "closed"
    assert str(ws.tenant_id) not in queued  # its emails were already sent

    async with get_sessionmaker()() as db:
        await bind_tenant(db, ws.tenant_id)
        await db.execute(update(NotificationOutbox).values(status="pending"))
        await db.commit()
    await beat.tick()
    assert str(ws.tenant_id) in queued
