"""Aggregates every /api/v1 router. Feature routers are added here as they land."""

from fastapi import APIRouter

from app.schemas.common import ERROR_RESPONSES

api_router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)
