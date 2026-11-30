"""Demo data loader (`make seed`). Safe to run more than once.

Creates two fictional tenants through the same services and jobs the API uses,
connected as the runtime app role, so the demo data obeys row-level security:

* Tunewave (music streaming): owner owner@tunewave.test / Passw0rd!. About 18,000
  generated tickets (infra/seed/tunewave_tickets.csv) are uploaded to object storage
  and imported through the real pipeline; six departments map every raw spelling in
  the file; SLA defaults; onboarding complete.
* Brightcart (e-commerce startup): owner owner@brightcart.test / Passw0rd!. No history;
  the e-commerce starter template is applied; onboarding complete.

Each also gets a demo portal customer, customer@<slug>.test / Passw0rd!, and Tunewave
has aarav@tunewave.test / Passw0rd! (Aarav Mehta).

Stage B (M4): Tunewave's history goes through the real issue-tree generator; the seed
then attaches curated fix steps, hides clusters of vague tickets, adds eight KB
articles and publishes v1 (publishing straight away is a seed-only shortcut: real
tenants review the draft in the console). Brightcart publishes its starter tree.

Stage B (M6): about 40 Tunewave tickets (IDs TW-…) and 5 Brightcart tickets (BC-…) in
every status, with replies, internal notes and a few image attachments, raised and
worked through the real ticket service.
"""

import asyncio
import csv
import io
import logging
import os
import re
import sys
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_engine, get_sessionmaker, get_sync_engine
from app.core.logging import configure_logging
from app.core.security import hash_password
from app.core.storage import get_object_store
from app.core.tenancy import bind_tenant
from app.jobs.analytics import refresh_rollups
from app.jobs.issue_tree import generate_issue_tree
from app.jobs.onboarding import import_upload, profile_upload
from app.models import (
    AgentPresence,
    BotAttempt,
    ChatSession,
    ClosureCode,
    CsatResponse,
    Customer,
    DatasetUpload,
    Department,
    HistoricalTicket,
    IssueNode,
    IssueNodeTicket,
    IssueTreeVersion,
    JobRun,
    Macro,
    MLRoutingConfig,
    ModelVersion,
    OnboardingState,
    ResolutionStep,
    Role,
    Tenant,
    Ticket,
    TicketDraft,
    User,
    UserRole,
)
from app.seed import tunewave
from app.services import (
    auth,
    departments,
    help_centre,
    issue_tree,
    kb,
    onboarding,
    tenants,
    tickets,
)
from app.services import (
    chat as chat_service,
)
from app.services.audit import Actor
from app.services.auth import ClientInfo, SignupInput

logger = logging.getLogger("apuris.seed")

PASSWORD = "Passw0rd!"  # noqa: S105 - documented demo password for fictional accounts
SEED_CLIENT = ClientInfo(ip=None, user_agent="apuris-seed")
TEAM_NAMES = (
    ("Meera Iyer", "agent"),
    ("Kabir Shah", "agent"),
    ("Ananya Bose", "agent"),
    ("Vikram Menon", "agent"),
    ("Sara Khan", "agent"),
    ("Neil Dsouza", "agent"),
    ("Riya Kapoor", "lead"),
    ("Arjun Nair", "lead"),
)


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


async def ensure_customer(
    tenant_id: uuid.UUID,
    slug: str,
    email: str | None = None,
    name: str = "Demo Customer",
) -> None:
    email = email or f"customer@{slug}.test"
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        found = (await db.execute(select(Customer).where(Customer.email == email))).first()
        if found:
            return
        db.add(
            Customer(
                tenant_id=tenant_id,
                email=email,
                full_name=name,
                password_hash=hash_password(PASSWORD),
                tier="standard",
                external_user_id=f"{slug}-{email.split('@')[0]}",
            )
        )
        await db.commit()


def seed_dir() -> Path:
    """infra/seed in the repo, mounted at /seed in docker compose."""
    configured = os.environ.get("APURIS_SEED_DIR") or os.environ.get("RELAY_SEED_DIR")
    if configured:
        return Path(configured)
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


async def seed_team(tenant_id: uuid.UUID, slug: str) -> None:
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        department_rows = list(
            (
                await db.scalars(
                    select(Department)
                    .where(Department.is_active.is_(True), Department.name != "Triage")
                    .order_by(Department.name)
                )
            ).all()
        )
        if not department_rows:
            return
        roles = {row.name: row for row in (await db.scalars(select(Role))).all()}
        for index, (name, role_name) in enumerate(TEAM_NAMES):
            email = f"{role_name}{index + 1}@{slug}.test"
            user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
            department = department_rows[index % len(department_rows)]
            if user is None:
                user = User(
                    tenant_id=tenant_id,
                    email=email,
                    full_name=name,
                    password_hash=hash_password(PASSWORD),
                    department_id=department.id,
                )
                db.add(user)
                await db.flush()
                db.add(
                    UserRole(
                        tenant_id=tenant_id,
                        user_id=user.id,
                        role_id=roles[role_name].id,
                    )
                )
            presence = (
                await db.execute(select(AgentPresence).where(AgentPresence.user_id == user.id))
            ).scalar_one_or_none()
            if presence is None:
                db.add(
                    AgentPresence(
                        tenant_id=tenant_id,
                        user_id=user.id,
                        status="online" if index < 6 else "away",
                        capacity=10,
                    )
                )
        for department in department_rows[:2]:
            department.round_robin_enabled = True
        if not (await db.execute(select(Macro.id).limit(1))).first():
            db.add_all(
                [
                    Macro(
                        tenant_id=tenant_id,
                        title="Acknowledge and investigate",
                        body_md="Hi {{customer.first_name}}, thanks for reporting this. I'm checking {{ticket.id}} now.\n\n— {{agent.first_name}}",
                        actions={"status": "in_progress"},
                    ),
                    Macro(
                        tenant_id=tenant_id,
                        title="Ask for more details",
                        body_md="Hi {{customer.first_name}}, could you share the device and app version you are using?",
                        actions={"status": "waiting_on_customer"},
                    ),
                ]
            )
        await db.commit()
    logger.info("seed_team", extra={"slug": slug, "members": len(TEAM_NAMES)})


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


# --- Stage B: issue trees and KB ---------------------------------------------------------


async def _generate_draft(tenant_id: uuid.UUID) -> uuid.UUID:
    """Run the generation job in-process, exactly as the worker would."""
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        job, _ = await issue_tree.start_generation(db, tenant_id, actor)
        job_id = job.id
        await db.commit()
    await asyncio.to_thread(generate_issue_tree, str(job_id), str(tenant_id))
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        done = await issue_tree.get_job(db, job_id)
        if done.status != "succeeded":
            raise RuntimeError(f"Tree generation failed: {done.error}")
        return uuid.UUID(done.result["version_id"])


def _subject_patterns() -> list[tuple[re.Pattern[str], str]]:
    out = []
    for issue in tunewave.ISSUES:
        key = issue.subjects[0]
        for subject in issue.subjects:
            pattern = re.escape(subject)
            pattern = re.sub(r"\\\{\w+\\\}", ".+", pattern)
            out.append((re.compile(f"^{pattern}$"), key))
    return out


async def _curate_tunewave(
    db: AsyncSession, tenant_id: uuid.UUID, version_id: uuid.UUID, actor: Actor
) -> dict[str, int]:
    """Match each generated issue to the catalogue it came from (by ticket subjects),
    attach that issue's curated steps, and hide clusters that match no issue."""
    patterns = _subject_patterns()
    nodes = await issue_tree.nodes_of(db, version_id)
    hidden = 0
    for leaf in [n for n in nodes if n.depth == 3]:
        subjects = (
            await db.execute(
                select(HistoricalTicket.subject)
                .join(
                    IssueNodeTicket,
                    IssueNodeTicket.historical_ticket_id == HistoricalTicket.id,
                )
                .where(IssueNodeTicket.issue_node_id == leaf.id)
                .limit(200)
            )
        ).scalars()
        votes = Counter(
            next((key for pattern, key in patterns if pattern.match(subject or "")), None)
            for subject in subjects
        )
        key, count = votes.most_common(1)[0] if votes else (None, 0)
        total = sum(votes.values())
        if key is None or count < 0.5 * total or leaf.default_department_id is None:
            await issue_tree.update_node(db, tenant_id, leaf.id, {"is_active": False}, actor)
            hidden += 1
            continue
        steps = [{"instruction_md": text} for text in tunewave.STEPS.get(key, [])]
        await issue_tree.put_steps(
            db,
            tenant_id,
            leaf.id,
            steps or [{"instruction_md": "Our team will help with this."}],
            actor,
        )
    # Hide groups and categories left without active children.
    for depth in (2, 1):
        nodes = await issue_tree.nodes_of(db, version_id)
        active_parents = {n.parent_id for n in nodes if n.is_active and n.depth == depth + 1}
        for parent in [n for n in nodes if n.depth == depth and n.is_active]:
            if parent.id not in active_parents:
                await issue_tree.update_node(db, tenant_id, parent.id, {"is_active": False}, actor)
    # Categories: name them after the team most of their active issues go to (what an
    # admin would do in the editor; keyword titles like "Code & step" are only defaults).
    names = {d.id: d.name for d in (await db.execute(select(Department))).scalars()}
    nodes = await issue_tree.nodes_of(db, version_id)
    parent_of = {n.id: n.parent_id for n in nodes}
    used: set[str] = set()
    for category in sorted((n for n in nodes if n.depth == 1), key=lambda n: -n.ticket_count):
        teams = Counter(
            n.default_department_id
            for n in nodes
            if n.depth == 3
            and n.is_active
            and n.parent_id is not None
            and parent_of.get(n.parent_id) == category.id
        )
        team = teams.most_common(1)[0][0] if teams else None
        name = names.get(team) if team else None
        if name in used:  # that team already names a category: use its biggest group
            groups = [n for n in nodes if n.parent_id == category.id and n.is_active]
            name = max(groups, key=lambda g: g.ticket_count).title if groups else None
        if name and name != category.title:
            await issue_tree.update_node(db, tenant_id, category.id, {"title": name}, actor)
        if name:
            used.add(name)
    return {"hidden_leaves": hidden}


async def seed_tunewave_tree(tenant_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        if await issue_tree.get_by_status(db, "published"):
            logger.info("seed_tunewave_tree_skipped", extra={"reason": "already published"})
            return
    version_id = await _generate_draft(tenant_id)
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        curated = await _curate_tunewave(db, tenant_id, version_id, actor)
        existing = {a.title for a in await kb.list_articles(db)}
        for title, body in tunewave.KB_ARTICLES:
            if title in existing:
                continue
            article = await kb.create(db, tenant_id, {"title": title, "body_md": body}, actor)
            await kb.set_status(db, tenant_id, article.id, "published", actor)
        version = await issue_tree.publish(db, tenant_id, version_id, actor)
        stats = version.stats
        await db.commit()
        logger.info(
            "seed_tunewave_tree_published",
            extra={
                "version_no": version.version_no,
                "coverage_pct": stats.get("coverage_pct"),
                "leaves": stats.get("leaves"),
                "noise_pct": stats.get("noise_pct"),
                "seconds": stats.get("timings", {}).get("total_s"),
                **curated,
            },
        )


async def seed_brightcart_tree(tenant_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        if await issue_tree.get_by_status(db, "published"):
            return
    version_id = await _generate_draft(tenant_id)  # no history: the starter tree
    async with get_sessionmaker()() as db:
        actor = await _owner_actor(db, tenant_id)
        await issue_tree.publish(db, tenant_id, version_id, actor)
        await db.commit()
    logger.info("seed_brightcart_tree_published")


async def reindex(tenant_id: uuid.UUID) -> None:
    """Rebuild the help-centre search index (idempotent; also fixes databases seeded
    before M5 added the index)."""
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        issues = await help_centre.rebuild_issue_index(db, tenant_id)
        articles = await kb.list_articles(db, "published")
        for article in articles:
            await help_centre.index_article(db, tenant_id, article, article.id)
        await db.commit()
    logger.info("seed_search_indexed", extra={"issues": issues, "articles": len(articles)})


# A 1x1 transparent PNG, the demo "screenshot".
DEMO_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)
DESCRIPTIONS = [
    "This started yesterday and I have tried a few things already. Can you help?",
    "It keeps happening every time I open the app on my phone. Please look into it.",
    "I followed the help article but it didn't work for me. Details below.",
    "Not sure what changed, this was working fine last week.",
]
DEMO_CUSTOMERS = [
    ("aarav@tunewave.test", "Aarav Mehta"),
    ("customer@tunewave.test", "Demo Customer"),
    ("priya@tunewave.test", "Priya Nair"),
    ("rohan@tunewave.test", "Rohan Das"),
]
# Where each demo ticket ends up, in turn.
LIFECYCLES = [
    [],
    ["in_progress"],
    ["in_progress", "waiting_on_customer"],
    ["in_progress", "resolved"],
    ["in_progress", "resolved", "closed"],
    ["in_progress"],
]


async def seed_tickets(tenant_id: uuid.UUID, slug: str, prefix: str, count: int) -> None:
    if slug == "tunewave":
        for email, name in DEMO_CUSTOMERS:
            await ensure_customer(tenant_id, slug, email, name)
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        if (await db.execute(select(Ticket.id).limit(1))).first():
            logger.info("seed_tickets_skipped", extra={"slug": slug})
            return
        tenant = await db.get(Tenant, tenant_id)
        assert tenant is not None  # noqa: S101 - seed script
        tenant.ticket_prefix = prefix
        owner = await _owner_actor(db, tenant_id)
        version = await issue_tree.get_by_status(db, "published")
        leaves = (
            list(
                (
                    await db.execute(
                        select(IssueNode)
                        .where(
                            IssueNode.version_id == version.id,
                            IssueNode.depth == 3,
                            IssueNode.is_active.is_(True),
                        )
                        .order_by(IssueNode.sort_order, IssueNode.title)
                    )
                ).scalars()
            )
            if version
            else []
        )
        customers = list((await db.execute(select(Customer).order_by(Customer.email))).scalars())
        store = get_object_store()
        closure_code_id = (
            await db.execute(select(ClosureCode.id).where(ClosureCode.name == "Fixed by agent"))
        ).scalar_one()
        for i in range(count):
            customer = customers[i % len(customers)]
            leaf = leaves[(i * 7) % len(leaves)] if leaves and i % 8 else None
            files = []
            if i % 5 == 0:
                key, _post, _ = tickets.presign_attachment(tenant_id, "screenshot.png", 100)
                store.upload(key, io.BytesIO(DEMO_PNG), "image/png")
                files.append(tickets.FileRef(key, "screenshot.png"))
            ticket = await tickets.create(
                db,
                tenant,
                customer,
                tickets.NewTicket(
                    subject=leaf.title if leaf else "Something else is wrong",
                    description=DESCRIPTIONS[i % len(DESCRIPTIONS)],
                    issue_node_id=leaf.id if leaf else None,
                    attachments=files,
                ),
                Actor("customer", customer.id),
            )
            steps = LIFECYCLES[i % len(LIFECYCLES)]
            if steps:
                if ticket.department_id:
                    await tickets.set_department(db, ticket, ticket.department_id, owner)
                await tickets.assign(db, ticket, owner.id, owner)
            for step_no, to in enumerate(steps):
                await tickets.transition(
                    db,
                    ticket,
                    to,
                    owner,
                    closure_code_id=closure_code_id if to == "resolved" else None,
                )
                if step_no == 0:
                    await tickets.add_comment(
                        db,
                        ticket,
                        "Thanks for reaching out, we're looking into this now.",
                        owner,
                    )
            if i % len(LIFECYCLES) == 5:
                await tickets.add_comment(
                    db,
                    ticket,
                    "Checked the account: looks like a known issue.",
                    owner,
                    True,
                )
        await db.commit()
    logger.info("seed_tickets", extra={"slug": slug, "count": count})


async def seed_chat_sessions(tenant_id: uuid.UUID) -> None:
    """Add a small, deterministic mix of chat-only, chat-ticket and abandoned sessions."""
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        existing_count = await db.scalar(select(func.count()).select_from(ChatSession))
        if existing_count and existing_count >= 30:
            await _export_chat_routing_eval(db, tenant_id)
            return
        tenant = await db.get(Tenant, tenant_id)
        assert tenant is not None  # noqa: S101 - seed script
        customers = list((await db.scalars(select(Customer).order_by(Customer.email))).all())
        users = list((await db.scalars(select(User).order_by(User.created_at))).all())
        leaves = list(
            (
                await db.scalars(
                    select(IssueNode)
                    .join(IssueTreeVersion, IssueNode.version_id == IssueTreeVersion.id)
                    .where(
                        IssueTreeVersion.status == "published",
                        IssueNode.depth == 3,
                        IssueNode.is_active.is_(True),
                    )
                    .order_by(IssueNode.sort_order)
                )
            ).all()
        )
        if not customers or not users or not leaves:
            logger.warning("seed_chat_skipped", extra={"reason": "demo tree or identities missing"})
            return
        for index in range(int(existing_count or 0), 30):
            outcome_group = index // 10
            leaf = leaves[(index * 3) % len(leaves)]
            customer = customers[index % len(customers)] if outcome_group != 2 else None
            session = ChatSession(
                tenant_id=tenant_id,
                customer_id=customer.id if customer else None,
                anonymous_id=None if customer else uuid.uuid4(),
                channel="portal" if index % 2 == 0 else "widget",
                language="en" if index % 3 else "hi-Latn",
                state="GREETING",
                context={},
            )
            db.add(session)
            await db.flush()
            path_nodes = []
            current: IssueNode | None = leaf
            while current:
                path_nodes.append(current)
                current = await db.get(IssueNode, current.parent_id) if current.parent_id else None
            path_nodes.reverse()
            path_labels = [node.title for node in path_nodes]
            instructions = list(
                (
                    await db.scalars(
                        select(ResolutionStep)
                        .where(ResolutionStep.issue_node_id == leaf.id)
                        .order_by(ResolutionStep.step_no)
                    )
                ).all()
            )
            step_texts = [step.instruction_md for step in instructions[:3]] or [
                "Restart the app and check whether the problem is still happening."
            ]
            await chat_service.path(db, session, [node.id for node in path_nodes])
            chat_service.patch(session, path=path_labels, steps=[], attempt=0)
            await chat_service.message(db, session, "customer", leaf.title)
            await chat_service.message(db, session, "bot", "I found a guide that may help.")
            if outcome_group == 2:
                session.state = "ABANDONED"
                session.outcome = "abandoned"
                session.ended_at = datetime.now(UTC)
                continue

            if outcome_group == 0:
                solved_at = index % 3 + 1
                for attempt_no in range(solved_at):
                    await chat_service.message(
                        db,
                        session,
                        "bot",
                        step_texts[min(attempt_no, len(step_texts) - 1)],
                    )
                    await chat_service.message(
                        db,
                        session,
                        "customer",
                        (
                            "That fixed it, thank you."
                            if attempt_no == solved_at - 1
                            else "I tried that but it still isn't working."
                        ),
                    )
                    db.add(
                        BotAttempt(
                            tenant_id=tenant_id,
                            session_id=session.id,
                            resolution_step_id=(
                                instructions[min(attempt_no, len(instructions) - 1)].id
                                if instructions
                                else None
                            ),
                            attempt_no=attempt_no + 1,
                            outcome=("helped" if attempt_no == solved_at - 1 else "not_helped"),
                        )
                    )
                session.state = "SOLVED"
                session.outcome = "self_solved"
                session.helpful = True
                session.ended_at = datetime.now(UTC)
                continue

            summary = (
                f"{leaf.title}: I followed the suggested steps, but the problem is still happening."
            )
            tried = step_texts[: min(2, len(step_texts))]
            for attempt_no, _instruction in enumerate(tried):
                db.add(
                    BotAttempt(
                        tenant_id=tenant_id,
                        session_id=session.id,
                        resolution_step_id=(instructions[attempt_no].id if instructions else None),
                        attempt_no=attempt_no + 1,
                        outcome="not_helped",
                    )
                )
            await chat_service.message(db, session, "customer", summary)
            ticket = await tickets.create(
                db,
                tenant,
                customer or customers[0],
                tickets.NewTicket(
                    subject=leaf.title,
                    description=summary,
                    issue_node_id=leaf.id,
                    channel="chat",
                    steps_tried=tried,
                    chat_session_id=str(session.id),
                    confirmed_summary=summary,
                    chat_path=path_labels,
                    user_summary=summary,
                ),
                Actor("customer", (customer or customers[0]).id),
            )
            confirmed_department_id = leaf.default_department_id or ticket.department_id
            if confirmed_department_id:
                await tickets.set_department(
                    db, ticket, confirmed_department_id, Actor("user", users[0].id)
                )
            await tickets.assign(db, ticket, users[0].id, Actor("user", users[0].id))
            await tickets.transition(db, ticket, "in_progress", Actor("user", users[0].id))
            session.state = "SENT"
            session.outcome = "ticket"
            session.ticket_id = ticket.id
            session.ended_at = datetime.now(UTC)
            draft = TicketDraft(
                tenant_id=tenant_id,
                session_id=session.id,
                bot_summary=f"Customer could not resolve {leaf.title} using the guide.",
                user_summary=summary,
                steps_tried=tried,
                predicted_department_id=ticket.department_id,
                predicted_priority=ticket.priority,
                confidence=ticket.routing_confidence,
                explanation={},
                confirmed=True,
                consent=True,
                created_ticket_id=ticket.id,
            )
            db.add(draft)
            if index % 2 == 1:
                closure_code_id = (
                    await db.execute(
                        select(ClosureCode.id).where(ClosureCode.name == "Fixed by agent")
                    )
                ).scalar_one()
                await tickets.transition(
                    db,
                    ticket,
                    "resolved",
                    Actor("user", users[0].id),
                    closure_code_id=closure_code_id,
                )
                db.add(
                    CsatResponse(
                        tenant_id=tenant_id,
                        ticket_id=ticket.id,
                        customer_id=(customer or customers[0]).id,
                        score=4,
                        comment="The team was helpful.",
                        channel="portal",
                    )
                )
        await db.commit()
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        await _export_chat_routing_eval(db, tenant_id)
    logger.info("seed_chat_sessions", extra={"slug": "tunewave", "count": 30})


async def _export_chat_routing_eval(db, tenant_id: uuid.UUID) -> None:  # type: ignore[no-untyped-def]
    rows = (
        await db.execute(
            select(Ticket, Department.name)
            .join(Department, Ticket.department_id == Department.id)
            .where(Ticket.channel == "chat", Ticket.routed_by == "human")
            .order_by(Ticket.created_at, Ticket.number)
        )
    ).all()
    destination = seed_dir() / "tunewave_chat_routing_eval.csv"
    with destination.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=["subject", "body", "department", "created", "issue_path"],
        )
        writer.writeheader()
        for ticket, department in rows:
            payload = ticket.source_payload or {}
            if not payload.get("chat_session_id"):
                continue
            writer.writerow(
                {
                    "subject": ticket.subject,
                    "body": payload.get("user_summary") or ticket.description,
                    "department": department,
                    "created": ticket.created_at.isoformat(),
                    "issue_path": " > ".join(
                        payload.get("path") or payload.get("issue_path") or []
                    ),
                }
            )


async def seed_routing(tenant_id: uuid.UUID, *, train_history: bool) -> None:
    """Enable startup zero-shot routing and train Tunewave once for the demo."""
    job_id: uuid.UUID | None = None
    async with get_sessionmaker()() as db:
        await bind_tenant(db, tenant_id)
        config = await db.scalar(select(MLRoutingConfig))
        if config is None:
            db.add(MLRoutingConfig(tenant_id=tenant_id, classifier_enabled=True))
        else:
            config.classifier_enabled = True
        if train_history:
            live = await db.scalar(
                select(ModelVersion.id)
                .where(ModelVersion.tenant_id == tenant_id, ModelVersion.is_live.is_(True))
                .limit(1)
            )
            if live is None:
                job = JobRun(
                    tenant_id=tenant_id,
                    kind="routing_train",
                    status="queued",
                    stage="queued",
                    progress=0,
                )
                db.add(job)
                await db.flush()
                job_id = job.id
        await db.commit()
    if job_id:
        from app.jobs.routing import train_routing

        await asyncio.to_thread(train_routing, str(job_id), str(tenant_id))


async def seed() -> None:
    for demo in (TUNEWAVE, BRIGHTCART):
        tenant_id, created = await ensure_tenant(demo)
        await ensure_customer(tenant_id, demo.slug)
        if demo is TUNEWAVE:
            await ensure_customer(tenant_id, demo.slug, "aarav@tunewave.test", "Aarav Mehta")
        logger.info("seed_tenant", extra={"slug": demo.slug, "new": created})
        if demo is TUNEWAVE:
            await seed_tunewave(tenant_id)
            await seed_tunewave_tree(tenant_id)
        else:
            await seed_brightcart(tenant_id)
            await seed_brightcart_tree(tenant_id)
        await seed_team(tenant_id, demo.slug)
        await reindex(tenant_id)
        if demo is TUNEWAVE:
            await seed_tickets(tenant_id, demo.slug, "TW", 40)
            await seed_chat_sessions(tenant_id)
            await seed_routing(tenant_id, train_history=True)
        else:
            await seed_tickets(tenant_id, demo.slug, "BC", 5)
            await seed_routing(tenant_id, train_history=False)
        rollups = await asyncio.to_thread(refresh_rollups, str(tenant_id))
        logger.info("seed_analytics_rollups", extra={"slug": demo.slug, **rollups})
    await get_engine().dispose()
    get_sync_engine().dispose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    asyncio.run(seed())
    logger.info("seed_complete")


if __name__ == "__main__":
    main()
