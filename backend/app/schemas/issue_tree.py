import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.common import PatchModel

Priority = Literal["P1", "P2", "P3", "P4"]
VersionStatus = Literal["draft", "published", "archived"]
VersionSource = Literal["generated", "template", "manual"]
NodeSource = Literal["generated", "edited", "manual"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Icon = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]
Markdown = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version_no: int
    status: VersionStatus
    source: VersionSource
    coverage_pct: float | None
    created_by: uuid.UUID | None
    based_on_id: uuid.UUID | None
    published_at: datetime | None
    created_at: datetime
    updated_at: datetime


class VersionList(BaseModel):
    items: list[VersionOut]


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    step_no: int
    instruction_md: str
    kb_article_id: uuid.UUID | None
    needs_review: bool


class NodeOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    parent_id: uuid.UUID | None
    depth: int
    title: str
    slug: str
    description: str
    icon: str | None
    sort_order: int
    default_department_id: uuid.UUID | None
    default_priority: Priority | None
    is_active: bool
    source: NodeSource
    ticket_count: int
    keywords: list[str]
    department_purity: float | None = Field(
        description="0..1 share of the node's tickets in its default team"
    )
    steps: list[StepOut] = Field(default_factory=list, description="Fix steps (issues only)")
    needs_review: bool = Field(description="An issue whose steps haven't been reviewed")


class ProblemOut(BaseModel):
    node_id: uuid.UUID | None
    code: str
    message: str


class VersionDetail(VersionOut):
    stats: dict[str, Any]
    nodes: list[NodeOut] = Field(
        description="Every node, parents before children, siblings in order"
    )


class ValidationOut(BaseModel):
    valid: bool
    problems: list[ProblemOut]


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: JobStatus
    stage: str | None
    progress: float = Field(description="0-100")
    error: str | None
    result: dict[str, Any]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class GenerateResponse(BaseModel):
    job: JobOut
    created: bool = Field(description="False when a generation job was already running")


class NodeCreate(BaseModel):
    version_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    title: Title
    description: Description = ""
    icon: Icon | None = None
    default_department_id: uuid.UUID | None = None
    default_priority: Priority | None = None
    is_active: bool = True


class NodeUpdate(PatchModel):
    NOT_NULL = ("title", "description", "is_active")

    title: Title | None = None
    description: Description | None = None
    icon: Icon | None = None
    default_department_id: uuid.UUID | None = None
    default_priority: Priority | None = None
    is_active: bool | None = None


class NodeMoveRequest(BaseModel):
    parent_id: uuid.UUID | None = Field(
        description="New parent; null moves a category to the top level"
    )
    position: int | None = Field(
        default=None, ge=0, description="Index among the new siblings; null appends"
    )


class NodeReorderRequest(BaseModel):
    version_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    ordered_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class NodeMergeRequest(BaseModel):
    source_id: uuid.UUID = Field(description="Removed after the merge")
    target_id: uuid.UUID = Field(
        description="Keeps its title and receives tickets, children and steps"
    )


class NodeSplitRequest(BaseModel):
    ticket_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    title: Title


class StepIn(BaseModel):
    instruction_md: Markdown
    kb_article_id: uuid.UUID | None = None


class StepsReplace(BaseModel):
    steps: list[StepIn] = Field(max_length=3)


class StepList(BaseModel):
    items: list[StepOut]


class SampleTicket(BaseModel):
    id: uuid.UUID
    subject: str | None
    body: str
    department_id: uuid.UUID | None
    priority: Priority | None
    opened_at: datetime
    resolved_at: datetime | None


class SampleTicketList(BaseModel):
    items: list[SampleTicket]


# --- KB -----------------------------------------------------------------------------------

KbStatus = Literal["draft", "published"]
KbTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
KbBody = Annotated[str, StringConstraints(max_length=50_000)]


class KbArticleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    slug: str
    body_md: str
    status: KbStatus
    updated_by: uuid.UUID | None
    published_at: datetime | None
    created_at: datetime
    updated_at: datetime


class KbArticleList(BaseModel):
    items: list[KbArticleOut]


class KbArticleCreate(BaseModel):
    title: KbTitle
    body_md: KbBody = ""


class KbArticleUpdate(PatchModel):
    NOT_NULL = ("title", "body_md")

    title: KbTitle | None = None
    body_md: KbBody | None = None
