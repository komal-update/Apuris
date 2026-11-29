"""Aggregates every /api/v1 router."""

from fastapi import APIRouter

from app.api.v1 import (
    analytics,
    auth,
    chat,
    help,
    issue_tree,
    kb,
    onboarding,
    portal,
    routing,
    sla,
    team,
    tenant,
    tickets,
    workspace,
)
from app.schemas.common import ERROR_RESPONSES

api_router = APIRouter(prefix="/api/v1", responses=ERROR_RESPONSES)
api_router.include_router(auth.router)
api_router.include_router(analytics.router)
api_router.include_router(team.router)
api_router.include_router(tenant.router)
api_router.include_router(onboarding.router)
api_router.include_router(issue_tree.router)
api_router.include_router(kb.router)
api_router.include_router(portal.router)
api_router.include_router(help.router)
api_router.include_router(tickets.router)
api_router.include_router(tickets.portal_router)
api_router.include_router(routing.router)
api_router.include_router(chat.router)
api_router.include_router(chat.console_router)
api_router.include_router(workspace.router)
api_router.include_router(sla.router)
