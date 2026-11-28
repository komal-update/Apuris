"""Demo data loader (`make seed`).

Milestone M1 has no tables to seed; M2 adds the two demo tenants (Tunewave and
Brightcart) and M3 imports Tunewave's ticket history through the onboarding pipeline.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402
from app.core.logging import configure_logging  # noqa: E402

logger = logging.getLogger("relay.seed")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    logger.info("seed_skipped", extra={"reason": "no seedable tables until milestone M2"})


if __name__ == "__main__":
    main()
