import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

Status = Literal[
    "submitted", "with_team", "in_progress", "waiting_on_customer", "resolved", "closed"
]
Priority = Literal["P1", "P2", "P3", "P4"]


class FileRefIn(BaseModel):
    file_key: str = Field(max_length=500)
    original_name: str = Field(min_length=1, max_length=255)


class TicketCreate(BaseModel):
    """What a customer (or, from M7, the chatbot) sends to raise a ticket."""

    issue_node_id: uuid.UUID | None = None
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=15, max_length=20_000)
    steps_tried: list[str] = Field(default_factory=list, max_length=10)
    attachments: list[FileRefIn] = Field(default_factory=list, max_length=5)
    # Filled by the chatbot in M7.
    chat_session_id: str | None = Field(default=None, max_length=100)
    transcript_ref: str | None = Field(default=None, max_length=500)
    confirmed_summary: str | None = Field(default=None, max_length=5000)


class StaffTicketCreate(TicketCreate):
    customer_email: EmailStr
    customer_name: str | None = Field(default=None, max_length=120)
    priority: Priority | None = None
    channel: Literal["portal", "email", "chat", "api"] = "email"


class TransitionIn(BaseModel):
    to: Status
    reason: str | None = Field(default=None, min_length=1, max_length=2000)
    closure_code_id: uuid.UUID | None = None
    resolution_note: str | None = Field(default=None, max_length=5000)


class CsatIn(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class CsatOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    score: int
    comment: str | None
    channel: str
    at: datetime


class ChatTranscriptMessage(BaseModel):
    sender: str
    content: str
    at: datetime


class NotificationPreferences(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticket_updates: bool = True
    csat_requests: bool = True


class AssignIn(BaseModel):
    assignee_id: uuid.UUID | None


class TicketUpdate(BaseModel):
    department_id: uuid.UUID | None = None
    priority: Priority | None = None
    reason: str | None = Field(default=None, max_length=2000)


class BulkActionIn(BaseModel):
    ticket_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    action: Literal["assign", "status", "priority", "department"]
    value: str | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=2000)
    closure_code_id: uuid.UUID | None = None
    resolution_note: str | None = Field(default=None, max_length=5000)


class RoutingReviewIn(BaseModel):
    department_id: uuid.UUID | None = None
    accept: bool = False
    reason: str | None = Field(default=None, max_length=2000)


class TicketLinkIn(BaseModel):
    linked_ticket_id: uuid.UUID
    type: Literal["duplicate", "related"]


class MergeIn(BaseModel):
    duplicate_ticket_id: uuid.UUID


class ClosureCodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    is_active: bool


class CommentIn(BaseModel):
    body_md: str = Field(min_length=1, max_length=20_000)
    is_internal: bool = False
    attachments: list[FileRefIn] = Field(default_factory=list, max_length=5)
    expected_revision: int | None = Field(default=None, ge=1)


class CustomerCommentIn(BaseModel):
    body_md: str = Field(min_length=1, max_length=20_000)
    attachments: list[FileRefIn] = Field(default_factory=list, max_length=5)


class AttachmentPresignIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)


class AttachmentPresignOut(BaseModel):
    file_key: str
    url: str
    fields: dict[str, str]
    expires_in: int


class RegisterAttachmentsIn(BaseModel):
    attachments: list[FileRefIn] = Field(min_length=1, max_length=5)


class DownloadOut(BaseModel):
    url: str
    expires_in: int


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    comment_id: uuid.UUID | None
    original_name: str
    mime_type: str
    size_bytes: int
    uploaded_by_type: str
    created_at: datetime


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    author_type: str
    author_id: uuid.UUID | None
    author_name: str | None = None
    body_md: str
    is_internal: bool
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    from_value: str | None
    to_value: str | None
    actor_type: str
    actor_id: uuid.UUID | None
    at: datetime


class TimerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str
    due_at: datetime
    met_at: datetime | None
    breached: bool
    remaining_minutes: int
    risk_probability: float | None = None
    risk_band: str | None = None
    risk_drivers: list[dict[str, str]] = Field(default_factory=list)


class Ref(BaseModel):
    id: uuid.UUID
    name: str


class CustomerRef(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    tier: str | None = None


class TicketSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    display_id: str
    subject: str
    status: Status
    priority: Priority
    channel: str
    department: Ref | None = None
    assignee: Ref | None = None
    created_at: datetime
    updated_at: datetime
    revision: int
    routing_confidence: float | None = None
    routed_by: str | None = None
    customer: CustomerRef | None = None
    first_reply_due_at: datetime | None = None
    first_reply_breached: bool = False
    first_reply_remaining_minutes: int | None = None
    sla_risk_probability: float | None = None
    sla_risk_band: str | None = None
    sla_risk_drivers: list[dict[str, str]] = Field(default_factory=list)


class TicketList(BaseModel):
    items: list[TicketSummary]
    next_cursor: int | None


class TicketDetail(TicketSummary):
    description: str
    issue_node_id: uuid.UUID | None
    issue_path: list[str]
    steps_tried: list[str]
    routed_by: str
    routing_explanation: dict[str, object] = Field(default_factory=dict)
    predicted_department_id: uuid.UUID | None = None
    source_payload: dict[str, object] = Field(default_factory=dict)
    first_responded_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    comments: list[CommentOut]
    attachments: list[AttachmentOut]
    events: list[EventOut]
    sla_timers: list[TimerOut]
    # Status moves the caller may make next.
    allowed_transitions: list[Status]
    csat_response: CsatOut | None = None
    chat_transcript: list[ChatTranscriptMessage] = Field(default_factory=list)
    closure_code: Ref | None = None
    resolution_note: str | None = None


class CommentList(BaseModel):
    items: list[CommentOut]
