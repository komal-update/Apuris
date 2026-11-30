"""Issue tree: versions, nodes, fix steps, validation and publishing (M4).

Rules enforced here, not in routes:

* Only a `draft` version can be edited; anything else raises 409 `version_locked`.
* A tenant has at most one draft (a new draft archives the old one, so nothing is lost)
  and at most one published version (publishing archives the previous one).
* The tree is always three levels: category (1) > group (2) > issue (3). A node can
  only move under a parent one level above it.
* Ticket counts are stored on every node and recomputed after each structural change:
  a leaf counts its assigned historical tickets, a parent sums its children.
* Publishing copies the version's ticket assignments to `historical_ticket.issue_node_id`.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.jobs import JOB_TIMEOUT_SECONDS
from app.models import (
    Department,
    HistoricalTicket,
    IssueNode,
    IssueNodeTicket,
    IssueTreeVersion,
    JobRun,
    KbArticle,
    ResolutionStep,
)
from app.services.audit import Actor, record

MAX_STEPS = 3
GENERATE_JOB = "issue_tree.generate"
LEAF_DEPTH = 3


class VersionLocked(AppError):
    status_code = 409
    code = "version_locked"


class TreeInvalid(AppError):
    status_code = 422
    code = "tree_invalid"


@dataclass
class Problem:
    node_id: uuid.UUID | None
    code: str
    message: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_id": str(self.node_id) if self.node_id else None,
            "code": self.code,
            "message": self.message,
        }


# --- Loading ------------------------------------------------------------------------------


async def list_versions(db: AsyncSession) -> list[IssueTreeVersion]:
    rows = await db.execute(select(IssueTreeVersion).order_by(IssueTreeVersion.version_no.desc()))
    return list(rows.scalars())


async def get_version(db: AsyncSession, version_id: uuid.UUID) -> IssueTreeVersion:
    version = await db.get(IssueTreeVersion, version_id)
    if version is None:
        raise NotFoundError("Tree version not found.")
    return version


async def get_by_status(db: AsyncSession, status: str) -> IssueTreeVersion | None:
    row = await db.execute(select(IssueTreeVersion).where(IssueTreeVersion.status == status))
    return row.scalars().first()


async def nodes_of(db: AsyncSession, version_id: uuid.UUID) -> list[IssueNode]:
    rows = await db.execute(
        select(IssueNode)
        .where(IssueNode.version_id == version_id)
        .order_by(IssueNode.depth, IssueNode.sort_order, IssueNode.title)
    )
    return list(rows.scalars())


async def steps_of(
    db: AsyncSession, node_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[ResolutionStep]]:
    out: dict[uuid.UUID, list[ResolutionStep]] = {}
    if not node_ids:
        return out
    rows = await db.execute(
        select(ResolutionStep)
        .where(ResolutionStep.issue_node_id.in_(list(node_ids)))
        .order_by(ResolutionStep.issue_node_id, ResolutionStep.step_no)
    )
    for step in rows.scalars():
        out.setdefault(step.issue_node_id, []).append(step)
    return out


async def get_node(db: AsyncSession, node_id: uuid.UUID) -> IssueNode:
    node = await db.get(IssueNode, node_id)
    if node is None:
        raise NotFoundError("Tree node not found.")
    return node


async def _editable_version(db: AsyncSession, version_id: uuid.UUID) -> IssueTreeVersion:
    version = await get_version(db, version_id)
    if version.status != "draft":
        raise VersionLocked(
            "Only a draft can be edited. Create a draft from the published tree first."
        )
    return version


async def _editable_node(db: AsyncSession, node_id: uuid.UUID) -> IssueNode:
    node = await get_node(db, node_id)
    await _editable_version(db, node.version_id)
    return node


# --- Generation jobs ----------------------------------------------------------------------


async def active_job(db: AsyncSession) -> JobRun | None:
    row = await db.execute(
        select(JobRun).where(JobRun.kind == GENERATE_JOB, JobRun.status.in_(("queued", "running")))
    )
    job = row.scalars().first()
    if job is not None and job.created_at < datetime.now(UTC) - timedelta(
        seconds=JOB_TIMEOUT_SECONDS
    ):
        # The worker died or RQ killed the job: let a new one start.
        job.status = "failed"
        job.error = "The job stopped responding."
        job.finished_at = datetime.now(UTC)
        await db.flush()
        return None
    return job


async def start_generation(
    db: AsyncSession, tenant_id: uuid.UUID, actor: Actor
) -> tuple[JobRun, bool]:
    """Create a queued generation job, or return the one already queued or running.

    Returns (job, created). The caller commits and then enqueues when created.
    """
    existing = await active_job(db)
    if existing is not None:
        return existing, False
    job = JobRun(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        kind=GENERATE_JOB,
        status="queued",
        stage="queued",
        created_by=actor.id if actor.type == "user" else None,
    )
    db.add(job)
    try:
        await db.flush()
    except IntegrityError:  # a concurrent request created one first
        await db.rollback()
        again = await active_job(db)
        if again is None:
            raise
        return again, False
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_tree.generate",
        entity="job_run",
        entity_id=job.id,
    )
    return job, True


async def get_job(db: AsyncSession, job_id: uuid.UUID) -> JobRun:
    job = await db.get(JobRun, job_id)
    if job is None or job.kind != GENERATE_JOB:
        raise NotFoundError("Job not found.")
    return job


async def fail_job(db: AsyncSession, job_id: uuid.UUID, message: str) -> None:
    await db.execute(
        update(JobRun)
        .where(JobRun.id == job_id)
        .values(status="failed", error=message, finished_at=func.now())
    )


# --- Versions -----------------------------------------------------------------------------


async def _next_version_no(db: AsyncSession) -> int:
    current = (await db.execute(select(func.max(IssueTreeVersion.version_no)))).scalar()
    return int(current or 0) + 1


async def _archive_draft(db: AsyncSession) -> None:
    await db.execute(
        update(IssueTreeVersion).where(IssueTreeVersion.status == "draft").values(status="archived")
    )
    await db.flush()


async def copy_as_draft(
    db: AsyncSession, tenant_id: uuid.UUID, source: IssueTreeVersion, actor: Actor
) -> IssueTreeVersion:
    """A new draft with copies of the source's nodes, steps and ticket assignments."""
    await _archive_draft(db)
    draft = IssueTreeVersion(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        version_no=await _next_version_no(db),
        status="draft",
        source=source.source,
        coverage_pct=source.coverage_pct,
        stats={**source.stats, "copied_from_version": source.version_no},
        created_by=actor.id if actor.type == "user" else None,
        based_on_id=source.id,
    )
    db.add(draft)
    await db.flush()
    nodes = await nodes_of(db, source.id)
    mapping = {n.id: uuid.uuid4() for n in nodes}
    for n in nodes:  # ordered by depth, so parents are inserted first
        db.add(
            IssueNode(
                id=mapping[n.id],
                tenant_id=tenant_id,
                version_id=draft.id,
                parent_id=mapping[n.parent_id] if n.parent_id else None,
                depth=n.depth,
                title=n.title,
                slug=n.slug,
                description=n.description,
                icon=n.icon,
                sort_order=n.sort_order,
                default_department_id=n.default_department_id,
                default_priority=n.default_priority,
                is_active=n.is_active,
                source=n.source,
                ticket_count=n.ticket_count,
                keywords=list(n.keywords),
                centroid=n.centroid,
                department_purity=n.department_purity,
                lineage_id=n.lineage_id,
            )
        )
    await db.flush()
    for node_id, steps in (await steps_of(db, list(mapping))).items():
        for s in steps:
            db.add(
                ResolutionStep(
                    tenant_id=tenant_id,
                    issue_node_id=mapping[node_id],
                    step_no=s.step_no,
                    instruction_md=s.instruction_md,
                    kb_article_id=s.kb_article_id,
                    needs_review=s.needs_review,
                )
            )
    if mapping:
        await db.execute(
            text(
                "INSERT INTO issue_node_ticket (tenant_id, version_id, historical_ticket_id, issue_node_id) "
                "SELECT t.tenant_id, :new_version, t.historical_ticket_id, m.new_id "
                "FROM issue_node_ticket t "
                "JOIN unnest(CAST(:old AS uuid[]), CAST(:new AS uuid[])) AS m(old_id, new_id) "
                "ON m.old_id = t.issue_node_id WHERE t.version_id = :old_version"
            ),
            {
                "new_version": draft.id,
                "old_version": source.id,
                "old": [str(k) for k in mapping],
                "new": [str(v) for v in mapping.values()],
            },
        )
    await db.flush()
    return draft


async def create_draft_from_published(
    db: AsyncSession, tenant_id: uuid.UUID, actor: Actor
) -> IssueTreeVersion:
    published = await get_by_status(db, "published")
    if published is None:
        raise NotFoundError("There's no published tree yet. Generate one first.")
    draft = await copy_as_draft(db, tenant_id, published, actor)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_tree.draft_created",
        entity="issue_tree_version",
        entity_id=draft.id,
        diff={"from": published.version_no},
    )
    return draft


async def restore_as_draft(
    db: AsyncSession, tenant_id: uuid.UUID, version_id: uuid.UUID, actor: Actor
) -> IssueTreeVersion:
    source = await get_version(db, version_id)
    if source.status == "draft":
        raise ConflictError("This version is already the draft.", code="already_draft")
    draft = await copy_as_draft(db, tenant_id, source, actor)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_tree.restored",
        entity="issue_tree_version",
        entity_id=draft.id,
        diff={"from": source.version_no},
    )
    return draft


async def validate(db: AsyncSession, version_id: uuid.UUID) -> list[Problem]:
    """Problems that block publishing: every active leaf has a title, a default department
    and at least one reviewed step; no active category or group is empty."""
    nodes = await nodes_of(db, version_id)
    active = [n for n in nodes if n.is_active]
    steps = await steps_of(db, [n.id for n in active if n.depth == LEAF_DEPTH])
    departments = {
        d.id
        for d in (
            await db.execute(select(Department).where(Department.is_active.is_(True)))
        ).scalars()
    }
    problems: list[Problem] = []
    if not any(n.depth == 1 for n in active):
        problems.append(Problem(None, "empty_tree", "The tree has no active categories."))
    children: dict[uuid.UUID, int] = {}
    for n in active:
        if n.parent_id:
            children[n.parent_id] = children.get(n.parent_id, 0) + 1
    by_id = {n.id: n for n in nodes}
    for n in active:
        # A node under an inactive parent is hidden anyway; don't nag about it.
        parent = by_id.get(n.parent_id) if n.parent_id else None
        if parent is not None and not parent.is_active:
            continue
        if n.depth < LEAF_DEPTH and not children.get(n.id):
            kind = "category" if n.depth == 1 else "group"
            problems.append(
                Problem(
                    n.id,
                    f"empty_{kind}",
                    f"“{n.title}” has no active {'groups' if n.depth == 1 else 'issues'}.",
                )
            )
        if n.depth != LEAF_DEPTH:
            continue
        if not n.title.strip():
            problems.append(Problem(n.id, "missing_title", "An issue has no title."))
        if n.default_department_id is None or n.default_department_id not in departments:
            problems.append(
                Problem(n.id, "missing_department", f"“{n.title}” needs a default team.")
            )
        node_steps = steps.get(n.id, [])
        if not any(not s.needs_review for s in node_steps):
            problems.append(
                Problem(
                    n.id, "steps_not_reviewed", f"“{n.title}” needs at least one reviewed fix step."
                )
            )
    return problems


async def publish(
    db: AsyncSession, tenant_id: uuid.UUID, version_id: uuid.UUID, actor: Actor
) -> IssueTreeVersion:
    version = await _editable_version(db, version_id)
    problems = await validate(db, version_id)
    if problems:
        raise TreeInvalid(
            "Fix these before publishing.", details={"problems": [p.as_dict() for p in problems]}
        )
    previous = await get_by_status(db, "published")
    if previous is not None:
        previous.status = "archived"
        await db.flush()
    version.status = "published"
    version.published_at = datetime.now(UTC)
    await db.flush()
    # historical_ticket.issue_node_id mirrors the published tree's assignments.
    await db.execute(
        update(HistoricalTicket)
        .where(HistoricalTicket.issue_node_id.is_not(None))
        .values(issue_node_id=None)
    )
    await db.execute(
        text(
            "UPDATE historical_ticket h SET issue_node_id = a.issue_node_id "
            "FROM issue_node_ticket a WHERE a.historical_ticket_id = h.id AND a.version_id = :v"
        ),
        {"v": version.id},
    )
    # The help centre searches the published tree.
    from app.services.help_centre import rebuild_issue_index

    await rebuild_issue_index(db, tenant_id)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_tree.published",
        entity="issue_tree_version",
        entity_id=version.id,
        diff={
            "version_no": version.version_no,
            "archived": previous.version_no if previous else None,
        },
    )
    return version


# --- Counts and slugs ---------------------------------------------------------------------


async def recount(db: AsyncSession, version_id: uuid.UUID) -> None:
    """Leaf counts from assignments; parents as the sum of their children."""
    await db.flush()
    await db.execute(
        text(
            "UPDATE issue_node n SET ticket_count = COALESCE(c.cnt, 0) FROM issue_node n2 "
            "LEFT JOIN (SELECT issue_node_id, count(*) AS cnt FROM issue_node_ticket "
            "WHERE version_id = :v GROUP BY issue_node_id) c ON c.issue_node_id = n2.id "
            "WHERE n.id = n2.id AND n.version_id = :v AND n.depth = 3"
        ),
        {"v": version_id},
    )
    for depth in (2, 1):
        await db.execute(
            text(
                "UPDATE issue_node p SET ticket_count = COALESCE((SELECT sum(c.ticket_count) "
                "FROM issue_node c WHERE c.parent_id = p.id), 0) "
                "WHERE p.version_id = :v AND p.depth = :d"
            ),
            {"v": version_id, "d": depth},
        )


async def _unique_slug(
    db: AsyncSession, version_id: uuid.UUID, title: str, exclude: uuid.UUID | None = None
) -> str:
    from apuris_ml.naming import slugify

    rows = await db.execute(
        select(IssueNode.id, IssueNode.slug).where(IssueNode.version_id == version_id)
    )
    taken = {slug for node_id, slug in rows if node_id != exclude}
    return slugify(title, taken, limit=70)


async def _next_sort(db: AsyncSession, version_id: uuid.UUID, parent_id: uuid.UUID | None) -> int:
    q = select(func.max(IssueNode.sort_order)).where(IssueNode.version_id == version_id)
    q = (
        q.where(IssueNode.parent_id == parent_id)
        if parent_id
        else q.where(IssueNode.parent_id.is_(None))
    )
    current = (await db.execute(q)).scalar()
    return int(current) + 1 if current is not None else 0


async def _renumber(
    db: AsyncSession,
    version_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    ordered: Sequence[uuid.UUID],
) -> None:
    for index, node_id in enumerate(ordered):
        await db.execute(update(IssueNode).where(IssueNode.id == node_id).values(sort_order=index))


async def _siblings(
    db: AsyncSession, version_id: uuid.UUID, parent_id: uuid.UUID | None
) -> list[IssueNode]:
    q = select(IssueNode).where(IssueNode.version_id == version_id)
    q = (
        q.where(IssueNode.parent_id == parent_id)
        if parent_id
        else q.where(IssueNode.parent_id.is_(None))
    )
    return list((await db.execute(q.order_by(IssueNode.sort_order, IssueNode.title))).scalars())


async def _check_department(db: AsyncSession, department_id: uuid.UUID | None) -> None:
    if department_id is not None and await db.get(Department, department_id) is None:
        raise NotFoundError("Department not found.", details={"field": "default_department_id"})


def _mark_edited(node: IssueNode) -> None:
    if node.source == "generated":
        node.source = "edited"


# --- Node editing -------------------------------------------------------------------------


async def create_node(
    db: AsyncSession, tenant_id: uuid.UUID, data: dict[str, Any], actor: Actor
) -> IssueNode:
    version = await _editable_version(db, data["version_id"])
    parent_id = data.get("parent_id")
    depth = 1
    if parent_id:
        parent = await get_node(db, parent_id)
        if parent.version_id != version.id:
            raise NotFoundError("Parent node not found in this version.")
        if parent.depth >= LEAF_DEPTH:
            raise AppError("Issues can't have children.", code="invalid_parent", status_code=422)
        depth = parent.depth + 1
    await _check_department(db, data.get("default_department_id"))
    node = IssueNode(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        version_id=version.id,
        parent_id=parent_id,
        depth=depth,
        title=data["title"],
        slug=await _unique_slug(db, version.id, data["title"]),
        description=data.get("description") or "",
        icon=data.get("icon"),
        sort_order=await _next_sort(db, version.id, parent_id),
        default_department_id=data.get("default_department_id"),
        default_priority=data.get("default_priority"),
        is_active=data.get("is_active", True),
        source="manual",
        keywords=[],
    )
    db.add(node)
    await db.flush()
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_node.created",
        entity="issue_node",
        entity_id=node.id,
        diff={"title": node.title},
    )
    return node


async def update_node(
    db: AsyncSession, tenant_id: uuid.UUID, node_id: uuid.UUID, data: dict[str, Any], actor: Actor
) -> IssueNode:
    node = await _editable_node(db, node_id)
    if "default_department_id" in data:
        await _check_department(db, data["default_department_id"])
    changed: dict[str, Any] = {}
    for field in (
        "title",
        "description",
        "icon",
        "is_active",
        "default_department_id",
        "default_priority",
    ):
        if field in data and getattr(node, field) != data[field]:
            changed[field] = str(data[field]) if isinstance(data[field], uuid.UUID) else data[field]
            setattr(node, field, data[field])
    if "title" in changed:
        node.slug = await _unique_slug(db, node.version_id, node.title, exclude=node.id)
    if changed.keys() & {"title", "description"}:
        _mark_edited(node)
    await db.flush()
    if changed:
        record(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action="issue_node.updated",
            entity="issue_node",
            entity_id=node.id,
            diff=changed,
        )
    return node


async def delete_node(
    db: AsyncSession, tenant_id: uuid.UUID, node_id: uuid.UUID, actor: Actor
) -> None:
    node = await _editable_node(db, node_id)
    version_id = node.version_id
    await db.delete(node)  # children, steps and assignments cascade
    await recount(db, version_id)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_node.deleted",
        entity="issue_node",
        entity_id=node_id,
        diff={"title": node.title},
    )


async def move_node(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    node_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    position: int | None,
    actor: Actor,
) -> IssueNode:
    node = await _editable_node(db, node_id)
    if parent_id is None:
        if node.depth != 1:
            raise AppError(
                "Only categories can be at the top level.", code="invalid_parent", status_code=422
            )
    else:
        parent = await get_node(db, parent_id)
        if parent.version_id != node.version_id:
            raise NotFoundError("Parent node not found in this version.")
        if parent.depth != node.depth - 1:
            raise AppError(
                "A node can only move under a parent one level above it "
                "(issues under groups, groups under categories).",
                code="invalid_parent",
                status_code=422,
            )
    old_parent = node.parent_id
    siblings = [s.id for s in await _siblings(db, node.version_id, parent_id) if s.id != node.id]
    index = len(siblings) if position is None else max(0, min(position, len(siblings)))
    siblings.insert(index, node.id)
    node.parent_id = parent_id
    await db.flush()
    await _renumber(db, node.version_id, parent_id, siblings)
    if old_parent != parent_id:
        rest = [s.id for s in await _siblings(db, node.version_id, old_parent)]
        await _renumber(db, node.version_id, old_parent, rest)
        await recount(db, node.version_id)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_node.moved",
        entity="issue_node",
        entity_id=node.id,
        diff={
            "from": str(old_parent) if old_parent else None,
            "to": str(parent_id) if parent_id else None,
            "position": index,
        },
    )
    await db.refresh(node)
    return node


async def reorder(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    ordered_ids: Sequence[uuid.UUID],
    actor: Actor,
) -> None:
    await _editable_version(db, version_id)
    current = {s.id for s in await _siblings(db, version_id, parent_id)}
    if set(ordered_ids) != current or len(ordered_ids) != len(current):
        raise AppError(
            "Send every child of the parent exactly once.", code="invalid_order", status_code=422
        )
    await _renumber(db, version_id, parent_id, ordered_ids)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_node.reordered",
        entity="issue_node",
        entity_id=parent_id,
    )


async def merge(
    db: AsyncSession, tenant_id: uuid.UUID, source_id: uuid.UUID, target_id: uuid.UUID, actor: Actor
) -> IssueNode:
    """Merge `source` into its sibling `target`: children (or tickets) and fix steps move to
    the target, then the source is deleted."""
    if source_id == target_id:
        raise AppError("Pick two different nodes.", code="invalid_merge", status_code=422)
    source = await _editable_node(db, source_id)
    target = await get_node(db, target_id)
    if target.version_id != source.version_id or target.parent_id != source.parent_id:
        raise AppError(
            "Only siblings (same parent) can be merged.", code="invalid_merge", status_code=422
        )
    version_id = source.version_id
    if source.depth == LEAF_DEPTH:
        await db.execute(
            update(IssueNodeTicket)
            .where(IssueNodeTicket.issue_node_id == source.id)
            .values(issue_node_id=target.id)
        )
        steps = await steps_of(db, [source.id, target.id])
        kept = steps.get(target.id, [])
        moved = steps.get(source.id, [])
        next_no = len(kept) + 1
        for step in moved:
            if next_no > MAX_STEPS:
                await db.delete(step)
                continue
            step.issue_node_id = target.id
            step.step_no = next_no
            next_no += 1
        target.keywords = list(dict.fromkeys([*target.keywords, *source.keywords]))[:12]
    else:
        children = await _siblings(db, version_id, source.id)
        offset = await _next_sort(db, version_id, target.id)
        for i, child in enumerate(children):
            child.parent_id = target.id
            child.sort_order = offset + i
    _mark_edited(target)
    await db.flush()
    await db.delete(source)
    await recount(db, version_id)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_node.merged",
        entity="issue_node",
        entity_id=target.id,
        diff={"merged": source.title, "into": target.title},
    )
    await db.refresh(target)
    return target


async def split(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    node_id: uuid.UUID,
    ticket_ids: Sequence[uuid.UUID],
    title: str,
    actor: Actor,
) -> IssueNode:
    """Move the chosen tickets of an issue into a new sibling issue."""
    node = await _editable_node(db, node_id)
    if node.depth != LEAF_DEPTH:
        raise AppError("Only issues can be split.", code="invalid_split", status_code=422)
    owned = set(
        (
            await db.execute(
                select(IssueNodeTicket.historical_ticket_id).where(
                    IssueNodeTicket.issue_node_id == node.id,
                    IssueNodeTicket.historical_ticket_id.in_(list(ticket_ids)),
                )
            )
        ).scalars()
    )
    if not owned or len(owned) != len(set(ticket_ids)):
        raise AppError(
            "Choose tickets that belong to this issue.", code="invalid_split", status_code=422
        )
    new = IssueNode(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        version_id=node.version_id,
        parent_id=node.parent_id,
        depth=LEAF_DEPTH,
        title=title,
        slug=await _unique_slug(db, node.version_id, title),
        description="",
        sort_order=node.sort_order + 1,
        default_department_id=node.default_department_id,
        default_priority=node.default_priority,
        source="manual",
        keywords=[],
    )
    db.add(new)
    await db.flush()
    siblings = [
        s.id for s in await _siblings(db, node.version_id, node.parent_id) if s.id != new.id
    ]
    siblings.insert(siblings.index(node.id) + 1, new.id)
    await _renumber(db, node.version_id, node.parent_id, siblings)
    await db.execute(
        update(IssueNodeTicket)
        .where(
            IssueNodeTicket.issue_node_id == node.id,
            IssueNodeTicket.historical_ticket_id.in_(owned),
        )
        .values(issue_node_id=new.id)
    )
    from apuris_ml.pipeline import PLACEHOLDER_STEP

    db.add(
        ResolutionStep(
            tenant_id=tenant_id,
            issue_node_id=new.id,
            step_no=1,
            instruction_md=PLACEHOLDER_STEP,
            needs_review=True,
        )
    )
    _mark_edited(node)
    await recount(db, node.version_id)
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_node.split",
        entity="issue_node",
        entity_id=new.id,
        diff={"from": node.title, "tickets": len(owned)},
    )
    await db.refresh(new)
    return new


async def put_steps(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    node_id: uuid.UUID,
    steps: Sequence[dict[str, Any]],
    actor: Actor,
) -> list[ResolutionStep]:
    """Replace an issue's fix steps (max 3). Saving clears every "needs review" flag."""
    node = await _editable_node(db, node_id)
    if node.depth != LEAF_DEPTH:
        raise AppError("Only issues have fix steps.", code="not_an_issue", status_code=422)
    if len(steps) > MAX_STEPS:
        raise AppError(f"At most {MAX_STEPS} steps.", code="too_many_steps", status_code=422)
    for item in steps:
        if item.get("kb_article_id") and await db.get(KbArticle, item["kb_article_id"]) is None:
            raise NotFoundError(
                "Knowledge-base article not found.", details={"field": "kb_article_id"}
            )
    await db.execute(delete(ResolutionStep).where(ResolutionStep.issue_node_id == node.id))
    await db.flush()
    out = []
    for i, item in enumerate(steps, start=1):
        step = ResolutionStep(
            tenant_id=tenant_id,
            issue_node_id=node.id,
            step_no=i,
            instruction_md=item["instruction_md"],
            kb_article_id=item.get("kb_article_id"),
            needs_review=False,
        )
        db.add(step)
        out.append(step)
    _mark_edited(node)
    await db.flush()
    record(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="resolution_steps.saved",
        entity="issue_node",
        entity_id=node.id,
        diff={"steps": len(steps)},
    )
    return out


async def sample_tickets(
    db: AsyncSession, node_id: uuid.UUID, limit: int = 10
) -> list[HistoricalTicket]:
    """Example tickets for a node: its own (an issue) or its descendants' (a parent),
    closest to the issue's centroid when one is known."""
    node = await get_node(db, node_id)
    if node.depth == LEAF_DEPTH:
        leaf_ids = [node.id]
    else:
        level = [node.id]
        leaf_ids = []
        for _ in range(LEAF_DEPTH - node.depth):
            level = list(
                (
                    await db.execute(select(IssueNode.id).where(IssueNode.parent_id.in_(level)))
                ).scalars()
            )
        leaf_ids = level
    if not leaf_ids:
        return []
    q = (
        select(HistoricalTicket)
        .join(IssueNodeTicket, IssueNodeTicket.historical_ticket_id == HistoricalTicket.id)
        .where(
            IssueNodeTicket.issue_node_id.in_(leaf_ids),
            IssueNodeTicket.version_id == node.version_id,
        )
    )
    if node.depth == LEAF_DEPTH and node.centroid is not None:
        q = q.order_by(
            HistoricalTicket.embedding.cosine_distance(node.centroid), HistoricalTicket.id
        )
    else:
        q = q.order_by(HistoricalTicket.opened_at.desc(), HistoricalTicket.id)
    return list((await db.execute(q.limit(limit))).scalars())
