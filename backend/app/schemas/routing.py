import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.issue_tree import JobOut


class RoutingSettingsUpdate(BaseModel):
    classifier_enabled: bool | None = None
    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class RoutingModelOut(BaseModel):
    task: str
    strategy: str
    version: str | None = None
    model_version_id: uuid.UUID | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    trained_at: datetime | None = None


class RoutingSettingsOut(BaseModel):
    classifier_enabled: bool
    confidence_threshold: float
    department: RoutingModelOut
    priority: RoutingModelOut
    latest_job: JobOut | None = None


class RoutingJobOut(BaseModel):
    job: JobOut
    created: bool
