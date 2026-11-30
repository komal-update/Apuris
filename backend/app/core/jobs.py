"""Enqueue background jobs on RQ, or run them in-process when JOBS_ASYNC=false (tests)."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from app.core.config import get_settings
from app.core.errors import AppError

logger = logging.getLogger("apuris.jobs")

# RQ kills a job that runs longer than this. Work still marked as running after it
# (a crashed worker, say) is treated as abandoned and may be started again.
JOB_TIMEOUT_SECONDS = 15 * 60


class JobQueueUnavailable(AppError):
    status_code = 503
    code = "jobs_unavailable"


async def enqueue(
    func: Callable[..., Any], *args: Any, job_timeout: int = JOB_TIMEOUT_SECONDS
) -> None:
    """Call only after the transaction that created the job's input has committed.

    Raises JobQueueUnavailable if the job couldn't be queued, so the caller can undo
    any "in progress" state it saved.
    """
    if not get_settings().jobs_async:
        await asyncio.to_thread(func, *args)
        return
    from app.worker import get_queue

    try:
        job = await asyncio.to_thread(
            get_queue().enqueue, func, *args, job_timeout=job_timeout, failure_ttl=7 * 24 * 3600
        )
    except Exception as exc:
        logger.exception("job_enqueue_failed", extra={"func": func.__name__})
        raise JobQueueUnavailable(
            "Background processing is unavailable right now. Try again in a minute."
        ) from exc
    logger.info("job_enqueued", extra={"job_id": job.id, "func": func.__name__})
