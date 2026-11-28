"""Enqueue background jobs on RQ, or run them in-process when JOBS_ASYNC=false (tests)."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger("relay.jobs")


async def enqueue(func: Callable[..., Any], *args: Any, job_timeout: int = 15 * 60) -> None:
    """Call only after the transaction that created the job's input has committed."""
    if not get_settings().jobs_async:
        await asyncio.to_thread(func, *args)
        return
    from app.worker import get_queue

    job = await asyncio.to_thread(
        get_queue().enqueue, func, *args, job_timeout=job_timeout, failure_ttl=7 * 24 * 3600
    )
    logger.info("job_enqueued", extra={"job_id": job.id, "func": func.__name__})
