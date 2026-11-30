"""Background job: generate a draft issue tree for a tenant (M4).

`generate_issue_tree(job_id, tenant_id)` runs in the RQ worker as the app role with the
tenant bound, like every other job (ADR 0006). It is idempotent:

* Embeddings are stored per ticket as they are computed (committed in batches) and
  reused on the next run, so a retry after a crash doesn't redo the slow part.
* The tree itself is written in one transaction that first deletes any version an
  earlier attempt of the same job wrote. A failure leaves the previous draft in place.
* Progress (stage + percent) is written to `job_run` in its own short transactions, so
  the console can poll it while the job runs.

Tenants with fewer than `tree_min_history` historical tickets get their industry's
starter tree, copied as a draft with source "template".
"""

import logging
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_sync_sessionmaker
from app.core.tenancy import bind_tenant_sync
from app.models import (
    Department,
    HistoricalTicket,
    IssueNode,
    IssueNodeTicket,
    IssueTreeVersion,
    JobRun,
    OnboardingState,
    ResolutionStep,
    Tenant,
)
from app.services.audit import Actor, record_sync
from app.services.starter_trees import template_for

logger = logging.getLogger("apuris.jobs.issue_tree")

VECTOR_WRITE_BATCH = 2000


@contextmanager
def _tenant_session(tenant_id: uuid.UUID) -> Iterator[Session]:
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, tenant_id)
        yield db


class _Progress:
    """Writes stage and percent to job_run, at most every 1% or on a stage change."""

    def __init__(self, job_id: uuid.UUID, tenant_id: uuid.UUID) -> None:
        self.job_id = job_id
        self.tenant_id = tenant_id
        self.stage = ""
        self.pct = -1.0

    def __call__(self, stage: str, pct: float) -> None:
        pct = round(min(100.0, max(0.0, pct)), 1)
        if stage == self.stage and pct - self.pct < 1 and pct < 100:
            return
        self.stage, self.pct = stage, pct
        with _tenant_session(self.tenant_id) as db:
            db.execute(
                update(JobRun).where(JobRun.id == self.job_id).values(stage=stage, progress=pct)
            )
            db.commit()


def _finish(job_id: uuid.UUID, tenant_id: uuid.UUID, **values: Any) -> None:
    with _tenant_session(tenant_id) as db:
        db.execute(
            update(JobRun)
            .where(JobRun.id == job_id)
            .values(finished_at=datetime.now(UTC), **values)
        )
        db.commit()


def generate_issue_tree(job_id: str, tenant_id: str) -> None:
    jid, tid = uuid.UUID(job_id), uuid.UUID(tenant_id)
    with _tenant_session(tid) as db:
        job = db.get(JobRun, jid)
        if job is None or job.status not in ("queued", "running"):
            logger.warning("tree_job_skipped", extra={"job_id": job_id})
            return
        job.status, job.stage, job.progress, job.started_at = (
            "running",
            "loading",
            0.0,
            datetime.now(UTC),
        )
        actor = Actor("user", job.created_by) if job.created_by else Actor.system()
        db.commit()
    progress = _Progress(jid, tid)
    started = time.monotonic()
    try:
        version_id = _run(jid, tid, actor, progress)
    except Exception as exc:
        logger.exception("tree_job_failed", extra={"job_id": job_id})
        _finish(jid, tid, status="failed", error=_message(exc))
        return
    _finish(
        jid,
        tid,
        status="succeeded",
        stage="done",
        progress=100.0,
        result={"version_id": str(version_id)},
    )
    logger.info(
        "tree_job_done", extra={"job_id": job_id, "seconds": round(time.monotonic() - started, 1)}
    )


def _message(exc: Exception) -> str:
    from app.core.errors import AppError

    if isinstance(exc, AppError):
        return exc.message
    return "Generating the tree failed. Try again, or contact support if it keeps failing."


def _run(job_id: uuid.UUID, tenant_id: uuid.UUID, actor: Actor, progress: _Progress) -> uuid.UUID:
    settings = get_settings()
    with _tenant_session(tenant_id) as db:
        count = db.execute(select(func.count()).select_from(HistoricalTicket)).scalar() or 0
    if count < settings.tree_min_history:
        progress("template", 50)
        return _write_template(job_id, tenant_id, actor, count)
    return _generate(job_id, tenant_id, actor, progress)


# --- Generated tree ------------------------------------------------------------------------


def _generate(
    job_id: uuid.UUID, tenant_id: uuid.UUID, actor: Actor, progress: _Progress
) -> uuid.UUID:
    from apuris_ml.cluster import ClusterParams
    from apuris_ml.embed import get_embedder
    from apuris_ml.llm import get_llm
    from apuris_ml.pipeline import TicketRecord, generate_tree

    settings = get_settings()
    progress("loading", 0)
    with _tenant_session(tenant_id) as db:
        rows = db.execute(
            select(
                HistoricalTicket.id,
                HistoricalTicket.subject,
                HistoricalTicket.body,
                HistoricalTicket.department_id,
                HistoricalTicket.priority,
                HistoricalTicket.resolved_at,
                HistoricalTicket.embedding,
            ).order_by(HistoricalTicket.opened_at, HistoricalTicket.id)
        ).all()
        departments = {str(d.id): d.name for d in db.execute(select(Department)).scalars()}
    tickets = [
        TicketRecord(
            id=str(r.id),
            subject=r.subject,
            body=r.body,
            department_id=str(r.department_id) if r.department_id else None,
            priority=r.priority,
            resolved=r.resolved_at is not None,
        )
        for r in rows
    ]
    existing = {str(r.id): list(r.embedding) for r in rows if r.embedding is not None}
    embedder = get_embedder(settings.embedding_model)
    draft = generate_tree(
        tickets,
        embedder,
        llm=get_llm(),
        params=ClusterParams(seed=settings.tree_seed),
        existing_vectors=existing,
        department_names=departments,
        progress=progress,
        batch_size=settings.embedding_batch_size,
    )
    _store_vectors(tenant_id, draft.new_vectors)

    with _tenant_session(tenant_id) as db:
        version = _new_draft_version(db, tenant_id, job_id, actor, source="generated")
        version.coverage_pct = draft.stats["coverage_pct"]
        version.stats = draft.stats
        taken: set[str] = set()
        node_rows: list[dict[str, Any]] = []
        step_rows: list[dict[str, Any]] = []
        assignment_rows: list[dict[str, Any]] = []
        for ci, category in enumerate(draft.categories):
            cat_id = uuid.uuid4()
            node_rows.append(
                _node(
                    tenant_id,
                    version.id,
                    cat_id,
                    None,
                    1,
                    category.title,
                    category.description,
                    ci,
                    taken,
                    keywords=category.keywords,
                )
            )
            for gi, group in enumerate(category.groups):
                group_id = uuid.uuid4()
                node_rows.append(
                    _node(
                        tenant_id,
                        version.id,
                        group_id,
                        cat_id,
                        2,
                        group.title,
                        group.description,
                        gi,
                        taken,
                        keywords=group.keywords,
                    )
                )
                for li, leaf in enumerate(group.leaves):
                    leaf_id = uuid.uuid4()
                    node_rows.append(
                        _node(
                            tenant_id,
                            version.id,
                            leaf_id,
                            group_id,
                            3,
                            leaf.title,
                            leaf.description,
                            li,
                            taken,
                            keywords=leaf.keywords,
                            centroid=leaf.centroid,
                            department_id=(
                                uuid.UUID(leaf.department_id) if leaf.department_id else None
                            ),
                            purity=leaf.department_purity,
                            priority=leaf.priority,
                            count=len(leaf.ticket_ids),
                        )
                    )
                    for no, instruction in enumerate(leaf.steps[:3], start=1):
                        step_rows.append(
                            _step(tenant_id, leaf_id, no, instruction, needs_review=True)
                        )
                    assignment_rows.extend(
                        {
                            "tenant_id": tenant_id,
                            "version_id": version.id,
                            "historical_ticket_id": uuid.UUID(t),
                            "issue_node_id": leaf_id,
                        }
                        for t in leaf.ticket_ids
                    )
        _insert_tree(db, node_rows, step_rows, assignment_rows)
        _recount_sync(db, version.id)
        record_sync(
            db,
            tenant_id=tenant_id,
            actor=actor,
            action="issue_tree.generated",
            entity="issue_tree_version",
            entity_id=version.id,
            diff={
                "version_no": version.version_no,
                "coverage_pct": draft.stats["coverage_pct"],
                "leaves": draft.stats.get("leaves"),
            },
        )
        db.commit()
        return version.id


def _store_vectors(tenant_id: uuid.UUID, vectors: dict[str, list[float]]) -> None:
    """Commit new embeddings in batches, so a later failure doesn't lose them."""
    items = list(vectors.items())
    for start in range(0, len(items), VECTOR_WRITE_BATCH):
        chunk = items[start : start + VECTOR_WRITE_BATCH]
        with _tenant_session(tenant_id) as db:
            db.execute(
                update(HistoricalTicket),
                [{"id": uuid.UUID(tid), "embedding": vector} for tid, vector in chunk],
            )
            db.commit()


# --- Starter template ----------------------------------------------------------------------


def _write_template(
    job_id: uuid.UUID, tenant_id: uuid.UUID, actor: Actor, history: int
) -> uuid.UUID:
    with _tenant_session(tenant_id) as db:
        version_id = write_template_tree(db, tenant_id, actor, job_id=job_id, history=history)
        db.commit()
        return version_id


def write_template_tree(
    db: Session,
    tenant_id: uuid.UUID,
    actor: Actor,
    *,
    job_id: uuid.UUID | None = None,
    history: int = 0,
) -> uuid.UUID:
    """Copy the tenant's starter tree into a new draft (caller commits)."""
    state = db.get(OnboardingState, tenant_id)
    tenant = db.get(Tenant, tenant_id)
    key, template = template_for(
        state.starter_template_key if state else None, tenant.industry if tenant else None
    )
    by_name = {d.name.casefold(): d.id for d in db.execute(select(Department)).scalars()}
    version = _new_draft_version(db, tenant_id, job_id, actor, source="template")
    version.stats = {"template": key, "tickets": history, "reason": "not enough ticket history"}
    taken: set[str] = set()
    node_rows: list[dict[str, Any]] = []
    step_rows: list[dict[str, Any]] = []
    for ci, category in enumerate(template["categories"]):
        cat_id = uuid.uuid4()
        node_rows.append(
            _node(
                tenant_id,
                version.id,
                cat_id,
                None,
                1,
                category["title"],
                category.get("description", ""),
                ci,
                taken,
                icon=category.get("icon"),
                source="manual",
            )
        )
        for gi, group in enumerate(category["groups"]):
            group_id = uuid.uuid4()
            node_rows.append(
                _node(
                    tenant_id,
                    version.id,
                    group_id,
                    cat_id,
                    2,
                    group["title"],
                    group.get("description", ""),
                    gi,
                    taken,
                    source="manual",
                )
            )
            for li, issue in enumerate(group["issues"]):
                leaf_id = uuid.uuid4()
                department = by_name.get(str(issue.get("department", "")).casefold())
                node_rows.append(
                    _node(
                        tenant_id,
                        version.id,
                        leaf_id,
                        group_id,
                        3,
                        issue["title"],
                        issue.get("description", ""),
                        li,
                        taken,
                        department_id=department,
                        priority=issue.get("priority"),
                        source="manual",
                    )
                )
                for no, instruction in enumerate(issue.get("steps", [])[:3], start=1):
                    # Curated template content, so it doesn't need review before publishing.
                    step_rows.append(_step(tenant_id, leaf_id, no, instruction, needs_review=False))
    _insert_tree(db, node_rows, step_rows, [])
    record_sync(
        db,
        tenant_id=tenant_id,
        actor=actor,
        action="issue_tree.template_applied",
        entity="issue_tree_version",
        entity_id=version.id,
        diff={"template": key, "version_no": version.version_no},
    )
    return version.id


# --- Shared helpers ------------------------------------------------------------------------


def _new_draft_version(
    db: Session, tenant_id: uuid.UUID, job_id: uuid.UUID | None, actor: Actor, *, source: str
) -> IssueTreeVersion:
    if job_id is not None:
        # A retry of the same job replaces whatever an earlier attempt wrote.
        db.execute(delete(IssueTreeVersion).where(IssueTreeVersion.job_id == job_id))
    db.execute(
        update(IssueTreeVersion).where(IssueTreeVersion.status == "draft").values(status="archived")
    )
    current = db.execute(select(func.max(IssueTreeVersion.version_no))).scalar()
    version = IssueTreeVersion(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        version_no=int(current or 0) + 1,
        status="draft",
        source=source,
        stats={},
        created_by=actor.id if actor.type == "user" else None,
        job_id=job_id,
    )
    db.add(version)
    db.flush()
    return version


def _node(
    tenant_id: uuid.UUID,
    version_id: uuid.UUID,
    node_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    depth: int,
    title: str,
    description: str,
    sort_order: int,
    taken: set[str],
    *,
    keywords: Sequence[str] = (),
    centroid: Sequence[float] | None = None,
    department_id: uuid.UUID | None = None,
    purity: float | None = None,
    priority: str | None = None,
    count: int = 0,
    icon: str | None = None,
    source: str = "generated",
) -> dict[str, Any]:
    from apuris_ml.naming import slugify

    title = (title or "Untitled").strip()[:120]
    return {
        "id": node_id,
        "tenant_id": tenant_id,
        "version_id": version_id,
        "parent_id": parent_id,
        "depth": depth,
        "title": title,
        "slug": slugify(title, taken, limit=70),
        "description": (description or "")[:1000],
        "icon": icon,
        "sort_order": sort_order,
        "default_department_id": department_id if depth == 3 else None,
        "default_priority": (
            priority if depth == 3 and priority in ("P1", "P2", "P3", "P4") else None
        ),
        "is_active": True,
        "source": source,
        "ticket_count": count,
        "keywords": list(keywords)[:12],
        "centroid": list(centroid) if centroid is not None else None,
        "department_purity": purity,
        "lineage_id": uuid.uuid4(),
    }


def _step(
    tenant_id: uuid.UUID, node_id: uuid.UUID, no: int, instruction: str, *, needs_review: bool
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "issue_node_id": node_id,
        "step_no": no,
        "instruction_md": instruction,
        "needs_review": needs_review,
    }


def _insert_tree(
    db: Session,
    nodes: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
) -> None:
    # Nodes are listed parent-first, but executemany doesn't guarantee row order across
    # batches, so insert one depth at a time.
    for depth in (1, 2, 3):
        level = [n for n in nodes if n["depth"] == depth]
        if level:
            db.execute(insert(IssueNode), level)
    if steps:
        db.execute(insert(ResolutionStep), steps)
    for start in range(0, len(assignments), 5000):
        db.execute(insert(IssueNodeTicket), assignments[start : start + 5000])
    db.flush()


def _recount_sync(db: Session, version_id: uuid.UUID) -> None:
    for depth in (2, 1):
        db.execute(
            text(
                "UPDATE issue_node p SET ticket_count = COALESCE((SELECT sum(c.ticket_count) "
                "FROM issue_node c WHERE c.parent_id = p.id), 0) WHERE p.version_id = :v AND p.depth = :d"
            ),
            {"v": version_id, "d": depth},
        )
