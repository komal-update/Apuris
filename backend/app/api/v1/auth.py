"""Staff authentication: sign-up, login, token refresh, logout, password reset, invitations."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Cookie, Response, status

from app.api.deps import DB, Client, CurrentStaff
from app.core.config import get_settings
from app.core.email import send_email
from app.schemas.auth import (
    AcceptedResponse,
    AcceptInvitationRequest,
    AuthResponse,
    ForgotPasswordRequest,
    InvitationPreview,
    LoginRequest,
    MeResponse,
    ResetPasswordRequest,
    SignupRequest,
    TenantOut,
    TokenResponse,
    UserOut,
)
from app.services import auth
from app.services.auth import IssuedTokens, StaffIdentity

router = APIRouter(prefix="/auth", tags=["auth"])

STAFF_COOKIE = "apuris_refresh"
LEGACY_STAFF_COOKIE = "relay_refresh"
STAFF_COOKIE_PATH = "/api/v1/auth"


def set_refresh_cookie(response: Response, name: str, path: str, token: str | None) -> None:
    if token is None:
        return
    settings = get_settings()
    response.set_cookie(
        name,
        token,
        max_age=settings.refresh_token_ttl_days * 24 * 3600,
        path=path,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


def clear_refresh_cookie(response: Response, name: str, path: str) -> None:
    settings = get_settings()
    response.delete_cookie(
        name, path=path, httponly=True, secure=settings.cookie_secure, samesite="lax"
    )


def me_response(identity: StaffIdentity) -> MeResponse:
    return MeResponse(
        user=UserOut.model_validate(identity.user),
        tenant=TenantOut.model_validate(identity.tenant),
        roles=identity.roles,
        permissions=identity.permissions,
    )


def _auth_response(
    response: Response, identity: StaffIdentity, tokens: IssuedTokens
) -> AuthResponse:
    set_refresh_cookie(response, STAFF_COOKIE, STAFF_COOKIE_PATH, tokens.refresh_token)
    clear_refresh_cookie(response, LEGACY_STAFF_COOKIE, STAFF_COOKIE_PATH)
    return AuthResponse(
        **me_response(identity).model_dump(),
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
    )


RefreshCookie = Annotated[str | None, Cookie(alias=STAFF_COOKIE)]
LegacyRefreshCookie = Annotated[str | None, Cookie(alias=LEGACY_STAFF_COOKIE)]


@router.post(
    "/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a workspace (tenant), its default roles and its owner",
)
async def signup(body: SignupRequest, db: DB, client: Client, response: Response) -> AuthResponse:
    identity, tokens = await auth.signup(db, auth.SignupInput(**body.model_dump()), client)
    await db.commit()
    return _auth_response(response, identity, tokens)


@router.post("/login", response_model=AuthResponse, summary="Staff login with email and password")
async def login(body: LoginRequest, db: DB, client: Client, response: Response) -> AuthResponse:
    identity, tokens = await auth.login(db, body.workspace, body.email, body.password, client)
    await db.commit()
    return _auth_response(response, identity, tokens)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Exchange the refresh cookie for a new access token (rotates the cookie)",
)
async def refresh(
    db: DB,
    response: Response,
    apuris_refresh: RefreshCookie = None,
    relay_refresh: LegacyRefreshCookie = None,
) -> TokenResponse:
    tokens = await auth.refresh(db, apuris_refresh or relay_refresh, "user")
    await db.commit()
    set_refresh_cookie(response, STAFF_COOKIE, STAFF_COOKIE_PATH, tokens.refresh_token)
    clear_refresh_cookie(response, LEGACY_STAFF_COOKIE, STAFF_COOKIE_PATH)
    return TokenResponse(access_token=tokens.access_token, expires_in=tokens.expires_in)


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke the current session"
)
async def logout(
    db: DB,
    response: Response,
    apuris_refresh: RefreshCookie = None,
    relay_refresh: LegacyRefreshCookie = None,
) -> Response:
    await auth.logout(db, apuris_refresh or relay_refresh, "user")
    await db.commit()
    response.status_code = status.HTTP_204_NO_CONTENT
    clear_refresh_cookie(response, STAFF_COOKIE, STAFF_COOKIE_PATH)
    clear_refresh_cookie(response, LEGACY_STAFF_COOKIE, STAFF_COOKIE_PATH)
    return response


@router.get("/me", response_model=MeResponse, summary="The signed-in staff user")
async def me(staff: CurrentStaff) -> MeResponse:
    return me_response(staff)


@router.post(
    "/password/forgot",
    response_model=AcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Email a password-reset link (always 202, whether or not the account exists)",
)
async def forgot_password(
    body: ForgotPasswordRequest, db: DB, client: Client, background: BackgroundTasks
) -> AcceptedResponse:
    email = await auth.request_password_reset(db, body.workspace, body.email, client)
    if email is not None:
        # Sent after the response, so known and unknown accounts answer equally fast.
        background.add_task(send_email, email)
    return AcceptedResponse()


@router.post(
    "/password/reset",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Set a new password with a reset token; signs out every session",
)
async def reset_password(body: ResetPasswordRequest, db: DB, client: Client) -> Response:
    await auth.reset_password(db, body.token, body.password, client)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/invitations/{token}",
    response_model=InvitationPreview,
    summary="Show who an invitation is for before accepting it",
)
async def preview_invitation(token: str, db: DB) -> InvitationPreview:
    invitation, role, tenant = await auth.preview_invitation(db, token)
    return InvitationPreview(
        email=invitation.email,
        role=role.name,
        tenant_name=tenant.name,
        workspace=tenant.slug,
        expires_at=invitation.expires_at,
    )


@router.post(
    "/invitations/accept",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Accept an invitation: set a name and password, and sign in",
)
async def accept_invitation(
    body: AcceptInvitationRequest, db: DB, client: Client, response: Response
) -> AuthResponse:
    identity, tokens = await auth.accept_invitation(
        db, body.token, body.full_name, body.password, client
    )
    await db.commit()
    return _auth_response(response, identity, tokens)
