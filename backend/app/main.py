"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute

from app.api import health
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware


def _operation_id(route: APIRoute) -> str:
    # Stable, readable operation IDs for the generated TypeScript client.
    return route.name


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Load the embedding model in the background (a few seconds), so the first help
    # centre search doesn't pay for it. Requests work meanwhile; they just wait for it.
    if get_settings().warm_embeddings:
        from app.services.embeddings import embed_sync

        def warm() -> None:
            try:
                embed_sync(["warm up"])
            except Exception:
                logging.getLogger("apuris.embeddings").exception("embedding_warmup_failed")

        asyncio.get_running_loop().run_in_executor(None, warm)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(
        title="Apuris API",
        version="0.1.0",
        description="Multi-tenant customer-support platform. All /api/v1 routes are tenant-scoped.",
        generate_unique_id_function=_operation_id,
        lifespan=lifespan,
    )
    register_error_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["X-Request-ID"],
        )
    # Added last so it is the outermost middleware and sees every response.
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    app.include_router(api_router)
    return app


app = create_app()
