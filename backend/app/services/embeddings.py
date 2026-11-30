"""Embeddings for the API process (KB articles now, search queries in M5).

The model loads lazily on first use and stays in memory (~500 MB). Calls run in a thread
so the event loop isn't blocked. If the model can't be loaded, callers get None and
carry on: an article without an embedding is still saved and searchable by text.
"""

import asyncio
import logging

from apuris_ml.embed import get_embedder
from apuris_ml.text import redact

from app.core.config import get_settings

logger = logging.getLogger("apuris.embeddings")


def embed_sync(texts: list[str]) -> list[list[float]]:
    embedder = get_embedder(get_settings().embedding_model)
    return [v.tolist() for v in embedder.embed([redact(t) for t in texts])]


async def embed_one(text: str) -> list[float] | None:
    try:
        return (await asyncio.to_thread(embed_sync, [text]))[0]
    except Exception:
        logger.exception("embedding_failed")
        return None
