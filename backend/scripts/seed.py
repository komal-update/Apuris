"""Demo data loader (`make seed`). Safe to run more than once.

Creates two fictional tenants through the same services the API uses, connected as the
runtime app role, so the demo data obeys row-level security like everything else:

* Tunewave (music streaming): owner owner@tunewave.test / Passw0rd!
* Brightcart (e-commerce startup): owner owner@brightcart.test / Passw0rd!

Each also gets a demo portal customer, customer@<slug>.test / Passw0rd!.
"""

import asyncio
import logging
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker
from app.core.logging import configure_logging
from app.core.security import hash_password
from app.core.tenancy import bind_tenant
from app.models import Customer
from app.services import auth, tenants
from app.services.auth import ClientInfo, SignupInput

logger = logging.getLogger("relay.seed")

PASSWORD = "Passw0rd!"  # noqa: S105 - documented demo password for fictional accounts
SEED_CLIENT = ClientInfo(ip=None, user_agent="relay-seed")


@dataclass(frozen=True)
class DemoTenant:
    name: str
    slug: str
    industry: str
    size_tier: str
    owner_name: str
    brand_color: str


TUNEWAVE = DemoTenant(
    "Tunewave", "tunewave", "music_streaming", "201-1000", "Maya Fernandes", "#7c3aed"
)
BRIGHTCART = DemoTenant("Brightcart", "brightcart", "ecommerce", "1-10", "Arjun Rao", "#ea580c")


async def ensure_tenant(demo: DemoTenant) -> tuple[uuid.UUID, bool]:
    """Create the tenant and its owner if missing. Returns (tenant_id, created)."""
    async with get_sessionmaker()() as db:
        existing = await tenants.find_by_slug(db, demo.slug)
        if existing:
            return existing.id, False
        identity, _ = await auth.signup(
            db,
            SignupInput(
                company_name=demo.name,
                slug=demo.slug,
                industry=demo.industry,
                size_tier=demo.size_tier,
                full_name=demo.owner_name,
                email=f"owner@{demo.slug}.test",
                password=PASSWORD,
            ),
            SEED_CLIENT,
        )
        identity.tenant.brand_color = demo.brand_color
        await db.commit()
        return identity.tenant.id, True


async def ensure_customer(tenant_id: uuid.UUID, slug: str) -> None:
    email = f"customer@{slug}.test"
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        found = (await db.execute(select(Customer).where(Customer.email == email))).first()
        if found:
            return
        db.add(
            Customer(
                tenant_id=tenant_id,
                email=email,
                full_name="Demo Customer",
                password_hash=hash_password(PASSWORD),
                tier="standard",
                external_user_id=f"{slug}-demo-1",
            )
        )
        await db.commit()


async def seed() -> None:
    for demo in (TUNEWAVE, BRIGHTCART):
        tenant_id, created = await ensure_tenant(demo)
        await ensure_customer(tenant_id, demo.slug)
        logger.info("seed_tenant", extra={"slug": demo.slug, "new": created})
    await get_engine().dispose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    asyncio.run(seed())
    logger.info("seed_complete")


if __name__ == "__main__":
    main()
