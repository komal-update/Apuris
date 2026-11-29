import re
import uuid
from datetime import date, datetime
from itertools import pairwise
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.schemas.auth import Email
from app.schemas.common import PatchModel
from app.services.ingest import TARGETS

Step = Literal["upload", "map", "validate", "departments", "sla"]
UploadStatus = Literal["uploaded", "validating", "needs_mapping", "ready", "failed"]
Priority = Literal["P1", "P2", "P3", "P4"]
MappingTarget = Literal[
    "title",
    "text",
    "department",
    "priority",
    "created_at",
    "resolved_at",
    "channel",
    "external_id",
    "ignore",
]
if set(TARGETS) != set(MappingTarget.__args__):  # type: ignore[attr-defined]
    raise RuntimeError("MappingTarget is out of sync with app.services.ingest.TARGETS")


# --- State ----------------------------------------------------------------------------------


class OnboardingSummary(BaseModel):
    tickets_imported: int
    departments: int
    sla_policies: int


class OnboardingStateOut(BaseModel):
    current_step: Step | Literal["done"]
    completed_steps: list[Step]
    used_starter_template: bool
    starter_template_key: str | None
    active_upload_id: uuid.UUID | None
    summary: OnboardingSummary


class OnboardingStatePatch(BaseModel):
    current_step: Step | Literal["done"] | None = Field(
        default=None, description="Move to a step you have reached."
    )
    complete_step: Step | None = Field(
        default=None, description="Mark a step complete (validated) and move to the next one."
    )

    @model_validator(mode="after")
    def _one_change(self) -> "OnboardingStatePatch":
        if self.current_step is None and self.complete_step is None:
            raise ValueError("Send current_step or complete_step.")
        return self


# --- Uploads --------------------------------------------------------------------------------


class PresignRequest(BaseModel):
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    size_bytes: int = Field(gt=0)


class PresignResponse(BaseModel):
    file_key: str
    url: str = Field(description="POST the file here as multipart/form-data.")
    fields: dict[str, str] = Field(description="Form fields to send before the file field.")
    expires_in: int


class RegisterUploadRequest(BaseModel):
    file_key: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    original_name: Annotated[str, StringConstraints(min_length=1, max_length=255)]


class ColumnProfile(BaseModel):
    name: str
    examples: list[str]


class UploadProfile(BaseModel):
    file_type: Literal["csv", "xlsx"]
    encoding: str | None
    delimiter: str | None
    row_count: int
    columns: list[ColumnProfile]
    sample_rows: list[list[str]]
    suggested_mapping: dict[str, MappingTarget]


class UploadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_name: str
    size_bytes: int
    row_count: int | None
    status: UploadStatus
    column_mapping: dict[str, MappingTarget] | None
    validation_report: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class UploadDetail(UploadOut):
    profile: UploadProfile | None


class UploadList(BaseModel):
    items: list[UploadOut]


class MappingRequest(BaseModel):
    mapping: dict[str, MappingTarget] = Field(
        description="Source column name to target field. Unlisted columns are ignored."
    )


# --- Departments ----------------------------------------------------------------------------

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Alias = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class DepartmentOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    email_alias: str | None
    is_active: bool
    round_robin_enabled: bool
    aliases: list[str] = Field(description="Raw department values from uploads mapped here.")
    ticket_count: int


class DepartmentList(BaseModel):
    items: list[DepartmentOut]


class DepartmentCreate(BaseModel):
    name: Name
    description: Description
    email_alias: Email | None = None
    aliases: list[Alias] = Field(default_factory=list, max_length=200)


class DepartmentUpdate(PatchModel):
    NOT_NULL = ("name", "description", "is_active", "aliases")

    name: Name | None = None
    description: Description | None = None
    email_alias: Email | None = None
    is_active: bool | None = None
    round_robin_enabled: bool | None = None
    aliases: list[Alias] | None = Field(default=None, max_length=200)


class MergeRequest(BaseModel):
    source_id: uuid.UUID = Field(description="Department to fold in; it is deleted.")
    target_id: uuid.UUID = Field(description="Department that remains.")


class PrefillRequest(BaseModel):
    upload_id: uuid.UUID


class PrefillResponse(BaseModel):
    created: int
    items: list[DepartmentOut]


# --- SLA and business hours -----------------------------------------------------------------

MAX_MINUTES = 60 * 24 * 90


class SlaPolicyIn(BaseModel):
    priority: Priority
    first_response_mins: int = Field(gt=0, le=MAX_MINUTES)
    resolution_mins: int = Field(gt=0, le=MAX_MINUTES)
    business_hours_only: bool = True

    @model_validator(mode="after")
    def _resolution_after_response(self) -> "SlaPolicyIn":
        if self.resolution_mins <= self.first_response_mins:
            raise ValueError(
                f"{self.priority}: resolution time must be longer than first-reply time."
            )
        return self


class SlaPolicyOut(SlaPolicyIn):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID


class SlaPolicyList(BaseModel):
    items: list[SlaPolicyOut]


class SlaPolicyReplace(BaseModel):
    items: list[SlaPolicyIn] = Field(min_length=4, max_length=4)

    @field_validator("items")
    @classmethod
    def _all_priorities(cls, items: list[SlaPolicyIn]) -> list[SlaPolicyIn]:
        if sorted(i.priority for i in items) != ["P1", "P2", "P3", "P4"]:
            raise ValueError("Send exactly one policy for each of P1, P2, P3 and P4.")
        return items


_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _check_time(value: str) -> str:
    if not _TIME.fullmatch(value) and value != "24:00":
        raise ValueError("Use 24-hour HH:MM.")
    return value


Clock = Annotated[str, AfterValidator(_check_time)]


class TimeRange(BaseModel):
    start: Clock
    end: Clock

    @model_validator(mode="after")
    def _ordered(self) -> "TimeRange":
        if self.end == self.start:
            raise ValueError("Opening periods must have different start and end times.")
        return self


class Holiday(BaseModel):
    date: date
    name: Annotated[str, StringConstraints(max_length=80)] = ""


Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class BusinessHoursIn(BaseModel):
    timezone: str = "Asia/Kolkata"
    weekly_schedule: dict[Weekday, list[TimeRange]]
    holidays: list[Holiday] = Field(default_factory=list, max_length=366)
    risk_thresholds: dict[str, float] = Field(
        default_factory=lambda: {"medium": 0.4, "high": 0.7}
    )

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        if value not in _timezones():
            raise ValueError("Unknown time zone.")
        return value

    @field_validator("weekly_schedule")
    @classmethod
    def _no_overlap(cls, value: dict[str, list[TimeRange]]) -> dict[str, list[TimeRange]]:
        for day, ranges in value.items():
            ordered = sorted(ranges, key=lambda r: r.start)
            for a, b in pairwise(ordered):
                if b.start < a.end:
                    raise ValueError(f"Opening periods on {day} overlap.")
        return value

    @field_validator("risk_thresholds")
    @classmethod
    def _valid_risk_thresholds(cls, value: dict[str, float]) -> dict[str, float]:
        if set(value) != {"medium", "high"}:
            raise ValueError("Set medium and high risk thresholds.")
        if not (0 <= value["medium"] < value["high"] <= 1):
            raise ValueError("Risk thresholds must satisfy 0 ≤ medium < high ≤ 1.")
        return value


class BusinessHoursOut(BusinessHoursIn):
    id: uuid.UUID


_TZ_CACHE: set[str] = set()


def _timezones() -> set[str]:
    if not _TZ_CACHE:
        _TZ_CACHE.update(available_timezones())
    return _TZ_CACHE


# --- Starter templates ----------------------------------------------------------------------


class TemplateDepartment(BaseModel):
    name: str
    description: str


class StarterTemplate(BaseModel):
    key: str
    name: str
    description: str
    departments: list[TemplateDepartment]


class StarterTemplateList(BaseModel):
    items: list[StarterTemplate]


class ApplyTemplateResponse(BaseModel):
    departments_created: int
    state: OnboardingStateOut
