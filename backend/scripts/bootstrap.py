"""One-shot setup run before the API starts: create the upload bucket, apply migrations."""

import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.project_rename import migrate_legacy_postgres_identifiers
from app.core.storage import ensure_bucket

logger = logging.getLogger("apuris.bootstrap")


def _with_retries(label: str, fn: Callable[[], object], attempts: int = 30) -> None:
    for attempt in range(1, attempts + 1):
        try:
            fn()
            return
        except Exception as exc:
            if attempt == attempts:
                raise
            logger.info("waiting", extra={"step": label, "attempt": attempt, "error": repr(exc)})
            time.sleep(1)


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    migrate_legacy_postgres_identifiers(settings)
    _with_retries("bucket", ensure_bucket)
    backend_dir = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend_dir,
        check=True,
    )
    logger.info("bootstrap_complete")


if __name__ == "__main__":
    main()
