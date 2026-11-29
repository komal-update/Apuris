"""Issue tree (M4): versions, generation jobs, nodes, fix steps and sample tickets.

Owners and admins (`issue_tree:write`) edit; agents and viewers (`issue_tree:read`) view.
Only draft versions can change (409 `version_locked` otherwise).
"""

import uuid
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import DB, Staff, require_permission
from app.core.jobs import JobQueueUnavailable, enqueue
from app.jobs.issue_tree import generate_issue_tree
from app.models import IssueNode, IssueTreeVersion, JobRun, ResolutionStep
from app.schemas.issue_tree import (
    GenerateResponse,
    JobOut,
    NodeCreate,
    NodeMergeRequest,
    NodeMoveRequest,
    NodeOut,
    NodeReorderRequest,
    NodeSource,
    NodeSplitRequest,
    NodeUpdate,
    Priority,
    ProblemOut,
    SampleTicket,
    SampleTicketList,
    StepList,
    StepOut,
    StepsReplace,
    ValidationOut,
    VersionDetail,
    VersionList,
    VersionOut,
)
from app.services import issue_tree

router = APIRouter(tags=["issue-tree"])

Read = Annotated[Staff, Depends(require_permission("issue_tree:read"))]
Write = Annotated[Staff, Depends(require_permission("issue_tree:write"))]


def node_out(node: IssueNode, steps: list[ResolutionStep] | None = None) -> NodeOut:
    steps = steps or []
    return NodeOut(
        id=node.id,
        version_id=node.version_id,
        parent_id=node.parent_id,
        depth=node.depth,
        title=node.title,
        slug=node.slug,
        description=node.description,
        icon=node.icon,
        sort_order=node.sort_order,
        default_department_id=node.default_department_id,
        default_priority=cast(Priority | None, node.default_priority),
        is_active=node.is_active,
        source=cast(NodeSource, node.source),
        ticket_count=node.ticket_count,
        keywords=list(node.keywords or []),
        department_purity=node.department_purity,
        steps=[StepOut.model_validate(s) for s in steps],
        needs_review=node.depth == 3 and (not steps or any(s.needs_review for s in steps)),
    )


async def _node_out(db: DB, node: IssueNode) -> NodeOut:
    steps = await issue_tree.steps_of(db, [node.id])
    return node_out(node, steps.get(node.id, []))


async def _detail(db: DB, version: IssueTreeVersion) -> VersionDetail:
    nodes = await issue_tree.nodes_of(db, version.id)
    steps = await issue_tree.steps_of(db, [n.id for n in nodes if n.depth == 3])
    return VersionDetail(
        **VersionOut.model_validate(version).model_dump(),
        stats=version.stats or {},
        nodes=[node_out(n, steps.get(n.id, [])) for n in nodes],
    )


# --- Versions and generation ---------------------------------------------------------------


@router.get("/issue-trees", response_model=VersionList, summary="Tree versions, newest first")
async def list_issue_tree_versions(db: DB, _: Read) -> VersionList:
    return VersionList(
        items=[VersionOut.model_validate(v) for v in await issue_tree.list_versions(db)]
    )


@router.post(
    "/issue-trees/generate",
    response_model=GenerateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Generate a draft tree from ticket history (or the starter template)",
)
async def generate_issue_tree_version(db: DB, staff: Write) -> GenerateResponse:
    job, created = await issue_tree.start_generation(db, staff.tenant.id, staff.actor)
    job_id = job.id
    await db.commit()
    if created:
        try:
            await enqueue(generate_issue_tree, str(job_id), str(staff.tenant.id))
        except JobQueueUnavailable:
            await issue_tree.fail_job(db, job_id, "Background processing is unavailable.")
            await db.commit()
            raise
    db.expire_all()
    job = await issue_tree.get_job(db, job_id)
    return GenerateResponse(job=JobOut.model_validate(job), created=created)


@router.get(
    "/issue-trees/jobs/active",
    response_model=JobOut | None,
    summary="The running generation job, if any",
)
async def get_active_issue_tree_job(db: DB, _: Read) -> JobRun | None:
    job = await issue_tree.active_job(db)
    await db.commit()
    return job


@router.get(
    "/issue-trees/jobs/{job_id}",
    response_model=JobOut,
    summary="Generation job status and progress",
)
async def get_issue_tree_job(job_id: uuid.UUID, db: DB, _: Read) -> JobRun:
    return await issue_tree.get_job(db, job_id)


@router.post(
    "/issue-trees/draft",
    response_model=VersionDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Start a new draft from the published tree",
)
async def create_issue_tree_draft(db: DB, staff: Write) -> VersionDetail:
    draft = await issue_tree.create_draft_from_published(db, staff.tenant.id, staff.actor)
    out = await _detail(db, draft)
    await db.commit()
    return out


@router.get(
    "/issue-trees/{version_id}",
    response_model=VersionDetail,
    summary="A version with all its nodes",
)
async def get_issue_tree_version(version_id: uuid.UUID, db: DB, _: Read) -> VersionDetail:
    return await _detail(db, await issue_tree.get_version(db, version_id))


@router.get(
    "/issue-trees/{version_id}/validation",
    response_model=ValidationOut,
    summary="What would stop this version from being published",
)
async def validate_issue_tree_version(version_id: uuid.UUID, db: DB, _: Read) -> ValidationOut:
    await issue_tree.get_version(db, version_id)
    problems = await issue_tree.validate(db, version_id)
    return ValidationOut(valid=not problems, problems=[ProblemOut(**p.as_dict()) for p in problems])


@router.post(
    "/issue-trees/{version_id}/publish",
    response_model=VersionOut,
    summary="Publish a draft (archives the current published version)",
)
async def publish_issue_tree_version(version_id: uuid.UUID, db: DB, staff: Write) -> VersionOut:
    version = await issue_tree.publish(db, staff.tenant.id, version_id, staff.actor)
    out = VersionOut.model_validate(version)
    await db.commit()
    return out


@router.post(
    "/issue-trees/{version_id}/restore",
    response_model=VersionDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Copy an older version into a new draft",
)
async def restore_issue_tree_version(version_id: uuid.UUID, db: DB, staff: Write) -> VersionDetail:
    draft = await issue_tree.restore_as_draft(db, staff.tenant.id, version_id, staff.actor)
    out = await _detail(db, draft)
    await db.commit()
    return out


# --- Nodes -----------------------------------------------------------------------------------


@router.post(
    "/issue-nodes",
    response_model=NodeOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a node to a draft",
)
async def create_issue_node(body: NodeCreate, db: DB, staff: Write) -> NodeOut:
    node = await issue_tree.create_node(db, staff.tenant.id, body.model_dump(), staff.actor)
    out = await _node_out(db, node)
    await db.commit()
    return out


@router.get("/issue-nodes/{node_id}", response_model=NodeOut, summary="One node")
async def get_issue_node(node_id: uuid.UUID, db: DB, _: Read) -> NodeOut:
    return await _node_out(db, await issue_tree.get_node(db, node_id))


@router.patch(
    "/issue-nodes/{node_id}",
    response_model=NodeOut,
    summary="Rename, describe, (de)activate or set defaults",
)
async def update_issue_node(node_id: uuid.UUID, body: NodeUpdate, db: DB, staff: Write) -> NodeOut:
    node = await issue_tree.update_node(
        db, staff.tenant.id, node_id, body.model_dump(exclude_unset=True), staff.actor
    )
    out = await _node_out(db, node)
    await db.commit()
    return out


@router.delete(
    "/issue-nodes/{node_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a node and its children",
)
async def delete_issue_node(node_id: uuid.UUID, db: DB, staff: Write) -> Response:
    await issue_tree.delete_node(db, staff.tenant.id, node_id, staff.actor)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/issue-nodes/{node_id}/move",
    response_model=NodeOut,
    summary="Move a node under another parent or position",
)
async def move_issue_node(
    node_id: uuid.UUID, body: NodeMoveRequest, db: DB, staff: Write
) -> NodeOut:
    node = await issue_tree.move_node(
        db, staff.tenant.id, node_id, body.parent_id, body.position, staff.actor
    )
    out = await _node_out(db, node)
    await db.commit()
    return out


@router.post(
    "/issue-nodes/reorder",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Set the order of a parent's children",
)
async def reorder_issue_nodes(body: NodeReorderRequest, db: DB, staff: Write) -> Response:
    await issue_tree.reorder(
        db,
        staff.tenant.id,
        body.version_id,
        body.parent_id,
        body.ordered_ids,
        staff.actor,
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/issue-nodes/merge",
    response_model=NodeOut,
    summary="Merge a node into its sibling",
)
async def merge_issue_nodes(body: NodeMergeRequest, db: DB, staff: Write) -> NodeOut:
    node = await issue_tree.merge(db, staff.tenant.id, body.source_id, body.target_id, staff.actor)
    out = await _node_out(db, node)
    await db.commit()
    return out


@router.post(
    "/issue-nodes/{node_id}/split",
    response_model=NodeOut,
    status_code=status.HTTP_201_CREATED,
    summary="Move chosen sample tickets into a new sibling issue",
)
async def split_issue_node(
    node_id: uuid.UUID, body: NodeSplitRequest, db: DB, staff: Write
) -> NodeOut:
    node = await issue_tree.split(
        db, staff.tenant.id, node_id, body.ticket_ids, body.title, staff.actor
    )
    out = await _node_out(db, node)
    await db.commit()
    return out


@router.get(
    "/issue-nodes/{node_id}/sample-tickets",
    response_model=SampleTicketList,
    summary="Example historical tickets for a node",
)
async def list_issue_node_sample_tickets(
    node_id: uuid.UUID, db: DB, _: Read, limit: int = Query(default=10, ge=1, le=50)
) -> SampleTicketList:
    tickets = await issue_tree.sample_tickets(db, node_id, limit)
    return SampleTicketList(
        items=[
            SampleTicket(
                id=t.id,
                subject=t.subject,
                body=t.body[:1000],
                department_id=t.department_id,
                priority=cast(Priority | None, t.priority),
                opened_at=t.opened_at,
                resolved_at=t.resolved_at,
            )
            for t in tickets
        ]
    )


@router.put(
    "/issue-nodes/{node_id}/steps",
    response_model=StepList,
    summary="Replace an issue's fix steps (max 3); clears 'needs review'",
)
async def replace_resolution_steps(
    node_id: uuid.UUID, body: StepsReplace, db: DB, staff: Write
) -> StepList:
    steps = await issue_tree.put_steps(
        db, staff.tenant.id, node_id, [s.model_dump() for s in body.steps], staff.actor
    )
    out = StepList(items=[StepOut.model_validate(s) for s in steps])
    await db.commit()
    return out
