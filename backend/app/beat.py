"""Once-a-minute housekeeping: `python -m app.beat`.

For every active tenant: close tickets resolved more than 7 days ago, then, if it has
unsent emails (new ones, or earlier failures to retry), queue the outbox job.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.jobs import enqueue
from app.core.logging import configure_logging
from app.core.tenancy import bind_tenant
from app.jobs.analytics import refresh_analytics
from app.jobs.outbox import deliver_outbox
from app.jobs.sla import run_sla_cycle
from app.models import NotificationOutbox
from app.services import chat, tickets

logger = logging.getLogger("apuris.beat")
INTERVAL_SECONDS = 60


async def tick() -> None:
    now = datetime.now(UTC)
    score_sla = now.minute % 5 == 0
    refresh_dashboard = now.minute == 0
    async with get_sessionmaker()() as db:
        rows = await db.execute(text("SELECT apuris_active_tenant_ids()"))
        tenant_ids: list[uuid.UUID] = [row[0] for row in rows]
    for tenant_id in tenant_ids:
        try:
            async with get_sessionmaker()() as db:
                await bind_tenant(db, tenant_id)
                closed = await tickets.close_stale_resolved(db)
                await chat.expire_idle(db)
                pending = await db.execute(
                    select(NotificationOutbox.id)
                    .where(NotificationOutbox.status == "pending")
                    .limit(1)
                )
                has_pending = pending.first() is not None
                await db.commit()
            if closed:
                logger.info(
                    "tickets_auto_closed",
                    extra={"tenant_id": str(tenant_id), "n": closed},
                )
            if has_pending:
                await enqueue(deliver_outbox, str(tenant_id))
            await enqueue(run_sla_cycle, str(tenant_id), score_sla)
            if refresh_dashboard:
                await enqueue(refresh_analytics, str(tenant_id))
        except Exception:
            logger.exception("beat_tenant_failed", extra={"tenant_id": str(tenant_id)})


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    logger.info("beat_starting")
    while True:
        await tick()
        await asyncio.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
