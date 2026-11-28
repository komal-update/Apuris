"""Import every model here so Alembic's metadata sees it."""

from app.models.base import Base, TenantScoped
from app.models.help import HelpEvent, SearchDocument
from app.models.identity import (
    ApiKey,
    AuditLog,
    AuthSession,
    Customer,
    Invitation,
    Permission,
    Role,
    RolePermission,
    Tenant,
    User,
    UserRole,
)
from app.models.issue_tree import (
    IssueNode,
    IssueNodeTicket,
    IssueTreeVersion,
    JobRun,
    KbArticle,
    ResolutionStep,
)
from app.models.onboarding import (
    BusinessHours,
    DatasetUpload,
    Department,
    DepartmentAlias,
    HistoricalTicket,
    OnboardingState,
    SlaPolicy,
)

__all__ = [
    "ApiKey",
    "AuditLog",
    "AuthSession",
    "Base",
    "BusinessHours",
    "Customer",
    "DatasetUpload",
    "Department",
    "DepartmentAlias",
    "HelpEvent",
    "HistoricalTicket",
    "Invitation",
    "IssueNode",
    "IssueNodeTicket",
    "IssueTreeVersion",
    "JobRun",
    "KbArticle",
    "OnboardingState",
    "Permission",
    "ResolutionStep",
    "Role",
    "RolePermission",
    "SearchDocument",
    "SlaPolicy",
    "Tenant",
    "TenantScoped",
    "User",
    "UserRole",
]
