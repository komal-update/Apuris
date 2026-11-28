"""Import every model here so Alembic's metadata sees it."""

from app.models.base import Base

__all__ = ["Base"]
