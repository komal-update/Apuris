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

__all__ = [
    "ApiKey",
    "AuditLog",
    "AuthSession",
    "Base",
    "Customer",
    "Invitation",
    "Permission",
    "Role",
    "RolePermission",
    "Tenant",
    "TenantScoped",
    "User",
    "UserRole",
]
