"""Starter issue trees for tenants without enough ticket history (app/seed/trees/).

Each tree names departments by the names its industry's onboarding template creates
(app/seed/templates/), so copied issues get a default team when those exist.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

TREES_DIR = Path(__file__).resolve().parents[1] / "seed" / "trees"
FALLBACK = "saas"


@lru_cache
def load_trees() -> dict[str, dict[str, Any]]:
    trees = {}
    for path in sorted(TREES_DIR.glob("*.json")):
        data = json.loads(path.read_text())
        trees[data["key"]] = data
    return trees


def template_for(starter_key: str | None, industry: str | None) -> tuple[str, dict[str, Any]]:
    """The tree for the starter template the tenant chose, else its industry, else SaaS."""
    trees = load_trees()
    for key in (starter_key, industry):
        if key and key in trees:
            return key, trees[key]
    return FALLBACK, trees[FALLBACK]
