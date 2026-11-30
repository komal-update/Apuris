"""Shared test helpers: create workspaces, users and customers through the real API."""

import re
import uuid
from dataclasses import dataclass, field

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.core.security import hash_password
from app.core.tenancy import bind_tenant
from app.models import Customer

PASSWORD = "Passw0rd!"


@dataclass
class Workspace:
    slug: str
    tenant_id: uuid.UUID
    owner_id: uuid.UUID
    owner_email: str
    token: str
    refresh_cookie: str
    users: dict[str, "Member"] = field(default_factory=dict)

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class Member:
    id: uuid.UUID
    email: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def unique_slug(prefix: str = "co") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


async def signup(client: AsyncClient, slug: str | None = None, **overrides: str) -> Workspace:
    slug = slug or unique_slug()
    body = {
        "company_name": f"{slug.title()} Ltd",
        "slug": slug,
        "industry": "saas",
        "size_tier": "11-50",
        "full_name": "Olive Owner",
        "email": f"owner@{slug}.test",
        "password": PASSWORD,
    } | overrides
    resp = await client.post("/api/v1/auth/signup", json=body)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    cookie = resp.cookies.get("apuris_refresh")
    client.cookies.clear()
    return Workspace(
        slug=slug,
        tenant_id=uuid.UUID(data["tenant"]["id"]),
        owner_id=uuid.UUID(data["user"]["id"]),
        owner_email=body["email"],
        token=data["access_token"],
        refresh_cookie=cookie or "",
    )


def token_from(text: str) -> str:
    match = re.search(r"token=([A-Za-z0-9._\-]+)", text)
    assert match, text
    return match.group(1)


async def add_member(
    client: AsyncClient, ws: Workspace, role: str, outbox: list, email: str | None = None  # type: ignore[type-arg]
) -> Member:
    """Invite and accept through the API; returns the new member signed in."""
    email = email or f"{role}-{uuid.uuid4().hex[:6]}@{ws.slug}.test"
    resp = await client.post(
        "/api/v1/team/invitations", json={"email": email, "role": role}, headers=ws.headers
    )
    assert resp.status_code == 201, resp.text
    token = token_from(outbox[-1].body)
    resp = await client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "full_name": f"{role.title()} Person", "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    client.cookies.clear()
    data = resp.json()
    member = Member(uuid.UUID(data["user"]["id"]), email, data["access_token"])
    ws.users[role] = member
    return member


async def create_customer(
    tenant_id: uuid.UUID, email: str, password: str | None = PASSWORD
) -> uuid.UUID:
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        customer = Customer(
            tenant_id=tenant_id,
            email=email,
            password_hash=hash_password(password) if password else None,
            full_name="Casey Customer",
        )
        db.add(customer)
        await db.commit()
        return customer.id


async def customer_ids(tenant_id: uuid.UUID) -> list[uuid.UUID]:
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        return list((await db.execute(select(Customer.id))).scalars())


async def upload_file(client: AsyncClient, ws: Workspace, name: str, data: bytes) -> dict:  # type: ignore[type-arg]
    """Presign, 'upload' to the in-memory store, register. Returns the upload after the
    profiling job (which runs inline in tests)."""
    from app.core.storage import MemoryObjectStore, get_object_store

    resp = await client.post(
        "/api/v1/onboarding/uploads/presign",
        json={"filename": name, "size_bytes": len(data)},
        headers=ws.headers,
    )
    assert resp.status_code == 200, resp.text
    key = resp.json()["file_key"]
    store = get_object_store()
    assert isinstance(store, MemoryObjectStore)
    store.put(key, data)
    resp = await client.post(
        "/api/v1/onboarding/uploads",
        json={"file_key": key, "original_name": name},
        headers=ws.headers,
    )
    assert resp.status_code == 201, resp.text
    detail = await client.get(f"/api/v1/onboarding/uploads/{resp.json()['id']}", headers=ws.headers)
    return detail.json()
