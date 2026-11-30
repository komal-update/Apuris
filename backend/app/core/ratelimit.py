"""Fixed-window rate limits in Redis."""

import logging

from app.core.errors import RateLimitedError
from app.core.redis import get_redis

logger = logging.getLogger("apuris.ratelimit")


async def hit(key: str, limit: int, window_seconds: int) -> int:
    """Count one attempt against `key`; raise 429 once the window's limit is exceeded.

    Fails open (logs and allows) if Redis is unreachable, so a Redis outage doesn't
    lock every user out.
    """
    redis = get_redis()
    full_key = f"rl:{key}"
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.incr(full_key)
            pipe.expire(full_key, window_seconds, nx=True)
            count, _ = await pipe.execute()
            ttl = await redis.ttl(full_key)
    except Exception as exc:
        logger.warning("rate_limit_unavailable", extra={"error": repr(exc)})
        return 0
    if int(count) > limit:
        raise RateLimitedError(
            "Too many attempts. Try again later.",
            details={"retry_after_seconds": max(int(ttl), 1)},
        )
    return int(count)


async def reset(key: str) -> None:
    try:
        await get_redis().delete(f"rl:{key}")
    except Exception as exc:
        logger.warning("rate_limit_unavailable", extra={"error": repr(exc)})
