"""RQ worker entry point: `python -m app.worker`."""

import logging

from redis import Redis
from rq import Queue, Worker

from app.core.config import get_settings
from app.core.logging import configure_logging


def get_queue() -> Queue:
    settings = get_settings()
    return Queue(settings.rq_queue, connection=Redis.from_url(settings.redis_url))


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    logging.getLogger("apuris.worker").info("worker_starting", extra={"queue": settings.rq_queue})
    connection = Redis.from_url(settings.redis_url)
    Worker([settings.rq_queue], connection=connection).work(with_scheduler=False)


if __name__ == "__main__":
    main()
