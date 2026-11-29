"""Minute scheduler entry point for breach detection, risk scoring and escalations."""

import asyncio
import uuid

from app.core.db import get_sessionmaker
from app.core.tenancy import bind_tenant
from app.services import sla_engine


def run_sla_cycle(tenant_id: str, score: bool = False) -> dict[str, int]:
    async def _run() -> dict[str, int]:
        parsed = uuid.UUID(tenant_id)
        async with get_sessionmaker()() as db:
            await bind_tenant(db, parsed)
            breached_count = await sla_engine.breached(db, parsed)
            scored_count = await sla_engine.score_tenant(db, parsed) if score else 0
            escalated_count = await sla_engine.fire_escalations(db, parsed)
            await db.commit()
            return {
                "breached": breached_count,
                "scored": scored_count,
                "escalated": escalated_count,
            }

    return asyncio.run(_run())
