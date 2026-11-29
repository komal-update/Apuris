"""Wire models for the portal and embedded assistant."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, EmailStr, Field, StringConstraints

MessageText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]
SummaryText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]


class StartChat(BaseModel):
    channel: Literal["portal", "widget"] = "portal"
    language: str = Field(default="en", pattern=r"^[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8}){0,3}$")
    issue_id: uuid.UUID | None = None
    query: MessageText | None = None
    identity: str | None = Field(default=None, max_length=4096)


class ChatAction(BaseModel):
    action: Literal["text", "issue", "category", "else", "fixed", "failed", "rate"]
    value: MessageText | None = None
    revision: int = Field(ge=1)


class DraftEdit(BaseModel):
    summary: SummaryText
    blocking: bool = False
    consent: bool = False
    revision: int = Field(ge=1)


class DraftUpload(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=10 * 1024 * 1024)


class DraftFile(BaseModel):
    file_key: str = Field(max_length=500)


class ChatIdentity(BaseModel):
    identity: str = Field(min_length=1, max_length=4096)


class ChatEmail(BaseModel):
    email: EmailStr


class ChatCode(ChatEmail):
    code: str = Field(pattern=r"^[0-9]{6}$")


class ChatButton(BaseModel):
    label: str
    action: str
    value: str | None = None


class ChatLine(BaseModel):
    sequence: int
    sender: str
    content: str
    sources: list[str]
    step: int | None = None


class ChatSimilarTicket(BaseModel):
    subject: str
    department: str | None
    similarity: float


class ChatDraftOut(BaseModel):
    summary: str
    steps_tried: list[str]
    team: str | None
    priority: str
    confidence: float | None
    terms: list[str]
    similar_tickets: list[ChatSimilarTicket] = Field(default_factory=list)
    reply_minutes: int | None
    blocking: bool
    consent: bool
    attachments: list[str]


class ChatTicketOut(BaseModel):
    id: uuid.UUID
    display_id: str
    team: str | None
    first_reply_due: datetime | None


class ChatOut(BaseModel):
    id: uuid.UUID
    state: str
    revision: int
    outcome: str | None
    resume: str | None = None
    email: str | None = None
    messages: list[ChatLine]
    buttons: list[ChatButton]
    path: list[str]
    draft: ChatDraftOut | None = None
    ticket: ChatTicketOut | None = None


class WidgetSettingsIn(BaseModel):
    allowed_origins: list[str] = Field(max_length=30)
    identity_public_key: str | None = Field(default=None, max_length=4096)
    retain_original: bool = False


class WidgetSettingsOut(WidgetSettingsIn):
    widget_key: str
    iframe_url: str
