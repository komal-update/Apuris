from fastapi.routing import APIRoute
from sqlalchemy import text

from app.core.db import get_engine
from app.services.permissions import DEFAULT_ROLES, PERMISSIONS

# Routes that are public by design (they authenticate the caller themselves).
PUBLIC = {
    "signup",
    "login",
    "refresh",
    "logout",
    "forgot_password",
    "reset_password",
    "preview_invitation",
    "accept_invitation",
    "get_portal_branding",
    "customer_login",
    "request_customer_otp",
    "verify_customer_otp",
    "customer_refresh",
    "customer_logout",
    # M5: the help centre is public by design (tenant from the slug, RLS-bound).
    "get_help_home",
    "get_help_tree",
    "get_help_category",
    "get_help_issue",
    "get_help_article",
    "search_help",
    "record_help_event",
    # The signed token authenticates this one-click rating route.
    "submit_email_csat",
}


# Chat uses an optional portal bearer or a session-scoped resume credential.
# Every session-scoped handler verifies ownership; creation and frame policy are public.
CHAT_BASE = "/portal/tenants/{slug}/chat"
CHAT_AUTH = {
    f"{CHAT_BASE}/sessions",
    f"{CHAT_BASE}/widget/frame-policy",
    *(
        f"{CHAT_BASE}/sessions/{{session_id}}{suffix}"
        for suffix in (
            "",
            "/messages",
            "/events",
            "/claim",
            "/identity",
            "/email/request",
            "/email/verify",
            "/draft",
            "/draft/uploads/presign",
            "/draft/uploads",
            "/draft/confirm",
        )
    ),
}


def api_routes(routes=None):
    """Every APIRoute under /api/v1, following included routers.

    Recent FastAPI versions keep included routers as wrappers instead of copying their
    routes, so walk `original_router` explicitly.
    """
    from app.api.v1.router import api_router

    for route in api_router.routes if routes is None else routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from api_routes(route.original_router.routes)
        elif hasattr(route, "routes"):
            yield from api_routes(route.routes)


def _dependency_names(dependant) -> set[str]:
    names = set()
    for dep in dependant.dependencies:
        if dep.call is not None:
            names.add(getattr(dep.call, "__name__", ""))
        names |= _dependency_names(dep)
    return names


def test_route_walker_finds_routes():
    names = {r.name for r in api_routes()}
    assert {"signup", "list_members", "customer_me"} <= names


def test_every_api_route_is_authenticated_or_explicitly_public():
    unguarded = []
    for route in api_routes():
        names = _dependency_names(route.dependant)
        guarded = any(
            n.startswith("require_") or n in {"current_staff", "current_customer"} for n in names
        )
        if not guarded and route.name not in PUBLIC and route.path not in CHAT_AUTH:
            unguarded.append(route.name)
    assert unguarded == []


def test_staff_routes_check_a_permission():
    """Apart from /auth/me, staff routes go through require_permission()."""
    missing = []
    for route in api_routes():
        names = _dependency_names(route.dependant)
        if "current_staff" in names and not any(n.startswith("require_") for n in names):
            missing.append(route.name)
    assert missing == ["me"]


async def test_permission_catalogue_matches_database():
    async with get_engine().connect() as conn:
        codes = {r[0] for r in await conn.execute(text("SELECT code FROM permission"))}
    assert codes == set(PERMISSIONS)


def test_default_roles_use_known_permissions():
    for codes in DEFAULT_ROLES.values():
        assert set(codes) <= set(PERMISSIONS)
    assert set(DEFAULT_ROLES["owner"]) == set(PERMISSIONS)
    assert "onboarding:write" not in DEFAULT_ROLES["agent"]
    assert "onboarding:write" not in DEFAULT_ROLES["viewer"]
