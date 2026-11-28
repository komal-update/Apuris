"""Demo data loader (`make seed`). Safe to run more than once.

Creates two fictional tenants through the same services and jobs the API uses,
connected as the runtime app role, so the demo data obeys row-level security:

* Tunewave (music streaming): owner owner@tunewave.test / Passw0rd!. About 18,000
  generated tickets (infra/seed/tunewave_tickets.csv) are uploaded to object storage
  and imported through the real pipeline; six departments map every raw spelling in
  the file; SLA defaults; onboarding complete.
* Brightcart (e-commerce startup): owner owner@brightcart.test / Passw0rd!. No history;
  the e-commerce starter template is applied; onboarding complete.

Each also gets a demo portal customer, customer@<slug>.test / Passw0rd!.
"""

import asyncio
import logging
import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker, get_sync_engine
from app.core.logging import configure_logging
from app.core.security import hash_password
from app.core.storage import get_object_store
from app.core.tenancy import bind_tenant
from app.jobs.onboarding import import_upload, profile_upload
from app.models import Customer, DatasetUpload, Department, OnboardingState, User
from app.seed import tunewave
from app.services import auth, departments, onboarding, tenants
from app.services.audit import Actor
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


def seed_dir() -> Path:
    """infra/seed in the repo, mounted at /seed in docker compose."""
    if os.environ.get("RELAY_SEED_DIR"):
        return Path(os.environ["RELAY_SEED_DIR"])
    mounted = Path("/seed")
    if mounted.is_dir():
        return mounted
    return Path(__file__).resolve().parents[2] / "infra" / "seed"


async def _owner_actor(db, tenant_id: uuid.UUID) -> Actor:  # type: ignore[no-untyped-def]
    await bind_tenant(db, tenant_id)
    owner = (await db.execute(select(User).order_by(User.created_at))).scalars().first()
    return Actor("user", owner.id if owner else None)


async def _finish(db, tenant_id: uuid.UUID, actor: Actor, steps: list[str]) -> None:  # type: ignore[no-untyped-def]
    for step in steps:
        await onboarding.update_state(
            db, tenant_id, current_step=None, complete_step=step, actor=actor
        )


async def seed_tunewave(tenant_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        state = await db.get(OnboardingState, tenant_id)
        if state and state.current_step == onboarding.DONE:
            logger.info("seed_tunewave_skipped", extra={"reason": "already onboarded"})
            return

    path = seed_dir() / "tunewave_tickets.csv"
    if not path.exists():
        tunewave.generate(path)
        logger.info("seed_csv_generated", extra={"path": str(path)})

    # Upload to object storage and register, exactly as the browser + API would.
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        key, _, _ = onboarding.presign(tenant_id, path.name, path.stat().st_size)
        with path.open("rb") as fh:
            get_object_store().upload(key, fh, "text/csv")
        upload = await onboarding.register_upload(db, tenant_id, key, path.name, actor)
        upload_id = upload.id
        await db.commit()

    # Run the profiling and import jobs in-process (the worker runs the same functions).
    await asyncio.to_thread(profile_upload, str(upload_id), str(tenant_id))
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        profiled = await db.get(DatasetUpload, upload_id)
        if profiled is None or profiled.profile is None:
            raise RuntimeError(
                f"Profiling the seed CSV failed: {profiled and profiled.validation_report}"
            )
        await onboarding.save_mapping(
            db, tenant_id, upload_id, profiled.profile["suggested_mapping"], actor
        )
        await onboarding.start_import(db, tenant_id, upload_id, actor)
        await db.commit()
    await asyncio.to_thread(import_upload, str(upload_id), str(tenant_id))

    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        imported = await db.get(DatasetUpload, upload_id)
        if imported is None or imported.status != "ready":
            raise RuntimeError(
                f"Importing the seed CSV failed: {imported and imported.validation_report}"
            )
        template = onboarding.load_templates()["music_streaming"]
        existing = {d.name for d in (await db.execute(select(Department))).scalars()}
        for item in template["departments"]:
            if item["name"] in existing:
                continue
            await departments.create(
                db,
                tenant_id,
                {
                    "name": item["name"],
                    "description": item["description"],
                    "email_alias": f"{item['name'].split()[0].lower()}@tunewave.test",
                    "aliases": tunewave.DEPARTMENTS[item["name"]] + item.get("aliases", []),
                },
                actor,
            )
        await _finish(db, tenant_id, actor, ["upload", "map", "validate", "departments", "sla"])
        await db.commit()
        report = imported.validation_report or {}
        logger.info(
            "seed_tunewave_imported",
            extra={k: report.get(k) for k in ("rows_total", "rows_imported", "rows_rejected")},
        )


async def seed_brightcart(tenant_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        state = await onboarding.get_state(db, tenant_id)
        if state.current_step == onboarding.DONE:
            return
        await onboarding.apply_template(db, tenant_id, "ecommerce", actor)
        await _finish(db, tenant_id, actor, ["departments", "sla"])
        await db.commit()


async def seed() -> None:
    for demo in (TUNEWAVE, BRIGHTCART):
        tenant_id, created = await ensure_tenant(demo)
        await ensure_customer(tenant_id, demo.slug)
        logger.info("seed_tenant", extra={"slug": demo.slug, "new": created})
        if demo is TUNEWAVE:
            await seed_tunewave(tenant_id)
        else:
            await seed_brightcart(tenant_id)
    await get_engine().dispose()
    get_sync_engine().dispose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    asyncio.run(seed())
    logger.info("seed_complete")


if __name__ == "__main__":
    main()
