"""Import every model here so Alembic's metadata sees it."""

from app.models.base import Base, TenantScoped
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
    "HistoricalTicket",
    "Invitation",
    "OnboardingState",
    "Permission",
    "Role",
    "RolePermission",
    "SlaPolicy",
    "Tenant",
    "TenantScoped",
    "User",
    "UserRole",
]
