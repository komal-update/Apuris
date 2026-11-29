"""Background job: send a tenant's pending outbox emails.

Queued right after a request that wrote outbox rows commits, and again every minute by
the beat process (app/beat.py), which is what retries failed sends. A row is given up
on (status 'failed') after MAX_ATTEMPTS. `FOR UPDATE SKIP LOCKED` lets two workers run
this at once without sending an email twice.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.db import get_sync_sessionmaker
from app.core.email import get_email_backend
from app.core.tenancy import bind_tenant_sync
from app.models import NotificationOutbox
from app.services.notifications import render

logger = logging.getLogger("relay.jobs.outbox")

MAX_ATTEMPTS = 5
BATCH = 100


def deliver_outbox(tenant_id: str) -> int:
    """Returns the number of emails sent."""
    sent = 0
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, uuid.UUID(tenant_id))
        rows = db.execute(
            select(NotificationOutbox)
            .where(NotificationOutbox.status == "pending")
            .order_by(NotificationOutbox.created_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        ).scalars()
        for row in rows:
            email = render(row.template, {**row.payload, "to": row.to})
            row.attempts += 1
            try:
                asyncio.run(get_email_backend().send(email))
            except Exception as exc:
                logger.warning("outbox_send_failed", extra={"id": str(row.id), "error": str(exc)})
                row.last_error = str(exc)[:500]
                if row.attempts >= MAX_ATTEMPTS:
                    row.status = "failed"
                continue
            row.status = "sent"
            row.sent_at = datetime.now(UTC)
            sent += 1
        db.commit()
    return sent
