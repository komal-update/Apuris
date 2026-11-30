"""End-customer portal: branding and customer authentication.

Customer tokens are rejected by every staff endpoint and staff tokens by these
(see app.api.deps). The refresh cookie has its own name and path.
"""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Cookie, Response, status

from app.api.deps import DB, Client, CurrentCustomer
from app.api.v1.auth import clear_refresh_cookie, set_refresh_cookie
from app.core.email import send_email
from app.core.errors import NotFoundError
from app.models import Customer
from app.schemas.auth import (
    AcceptedResponse,
    CustomerAuthResponse,
    CustomerLoginRequest,
    CustomerMeResponse,
    CustomerOut,
    OtpRequest,
    OtpVerifyRequest,
    PortalBranding,
    TokenResponse,
)
from app.services import auth, tenants
from app.services.auth import IssuedTokens
from app.services.tenants import PublicTenant

router = APIRouter(prefix="/portal", tags=["portal"])

PORTAL_COOKIE = "apuris_portal_refresh"
LEGACY_PORTAL_COOKIE = "relay_portal_refresh"
PORTAL_COOKIE_PATH = "/api/v1/portal/auth"
PortalCookie = Annotated[str | None, Cookie(alias=PORTAL_COOKIE)]
LegacyPortalCookie = Annotated[str | None, Cookie(alias=LEGACY_PORTAL_COOKIE)]


def _branding(tenant: PublicTenant) -> PortalBranding:
    return PortalBranding(
        name=tenant.name, slug=tenant.slug, brand_color=tenant.brand_color, logo_url=tenant.logo_url
    )


def _response(
    response: Response, customer: Customer, tenant: PublicTenant, tokens: IssuedTokens
) -> CustomerAuthResponse:
    set_refresh_cookie(response, PORTAL_COOKIE, PORTAL_COOKIE_PATH, tokens.refresh_token)
    clear_refresh_cookie(response, LEGACY_PORTAL_COOKIE, PORTAL_COOKIE_PATH)
    return CustomerAuthResponse(
        customer=CustomerOut.model_validate(customer),
        tenant=_branding(tenant),
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
    )


@router.get(
    "/tenants/{slug}",
    response_model=PortalBranding,
    summary="Public branding for a tenant's portal (name, colour, logo)",
)
async def get_portal_branding(slug: str, db: DB) -> PortalBranding:
    tenant = await tenants.find_by_slug(db, slug.lower())
    if tenant is None or tenant.status != "active":
        raise NotFoundError("This help centre doesn't exist.")
    return _branding(tenant)


@router.post("/auth/login", response_model=CustomerAuthResponse, summary="Customer password login")
async def customer_login(
    body: CustomerLoginRequest, db: DB, client: Client, response: Response
) -> CustomerAuthResponse:
    customer, tenant, tokens = await auth.customer_login(
        db, body.workspace, body.email, body.password, client
    )
    await db.commit()
    return _response(response, customer, tenant, tokens)


@router.post(
    "/auth/otp/request",
    response_model=AcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Email a one-time 6-digit sign-in code (always 202)",
)
async def request_customer_otp(
    body: OtpRequest, db: DB, client: Client, background: BackgroundTasks
) -> AcceptedResponse:
    email = await auth.request_customer_otp(db, body.workspace, body.email, client)
    if email is not None:
        background.add_task(send_email, email)  # after responding: no timing tell
    return AcceptedResponse()


@router.post(
    "/auth/otp/verify", response_model=CustomerAuthResponse, summary="Sign in with an emailed code"
)
async def verify_customer_otp(
    body: OtpVerifyRequest, db: DB, client: Client, response: Response
) -> CustomerAuthResponse:
    customer, tenant, tokens = await auth.verify_customer_otp(
        db, body.workspace, body.email, body.code, client
    )
    await db.commit()
    return _response(response, customer, tenant, tokens)


@router.post("/auth/refresh", response_model=TokenResponse, summary="Refresh a customer session")
async def customer_refresh(
    db: DB,
    response: Response,
    apuris_portal_refresh: PortalCookie = None,
    relay_portal_refresh: LegacyPortalCookie = None,
) -> TokenResponse:
    tokens = await auth.refresh(db, apuris_portal_refresh or relay_portal_refresh, "customer")
    await db.commit()
    set_refresh_cookie(response, PORTAL_COOKIE, PORTAL_COOKIE_PATH, tokens.refresh_token)
    clear_refresh_cookie(response, LEGACY_PORTAL_COOKIE, PORTAL_COOKIE_PATH)
    return TokenResponse(access_token=tokens.access_token, expires_in=tokens.expires_in)


@router.post(
    "/auth/logout", status_code=status.HTTP_204_NO_CONTENT, summary="End a customer session"
)
async def customer_logout(
    db: DB,
    response: Response,
    apuris_portal_refresh: PortalCookie = None,
    relay_portal_refresh: LegacyPortalCookie = None,
) -> Response:
    await auth.logout(db, apuris_portal_refresh or relay_portal_refresh, "customer")
    await db.commit()
    response.status_code = status.HTTP_204_NO_CONTENT
    clear_refresh_cookie(response, PORTAL_COOKIE, PORTAL_COOKIE_PATH)
    clear_refresh_cookie(response, LEGACY_PORTAL_COOKIE, PORTAL_COOKIE_PATH)
    return response


@router.get("/me", response_model=CustomerMeResponse, summary="The signed-in customer")
async def customer_me(current: CurrentCustomer) -> CustomerMeResponse:
    return CustomerMeResponse(
        customer=CustomerOut.model_validate(current.customer), tenant=_branding(current.tenant)
    )
