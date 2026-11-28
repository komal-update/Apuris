"""Permission catalogue and the default roles every tenant gets at sign-up.

The catalogue is stored in the `permission` table by migrations. When you add a code
here, add a migration that inserts it; tests/test_rbac.py checks the two match.
"""

PERMISSIONS: dict[str, str] = {
    "tenant:read": "View workspace settings",
    "tenant:write": "Change workspace settings and branding",
    "team:read": "View team members and invitations",
    "team:write": "Invite, deactivate and change the roles of team members",
    "audit:read": "View the audit log",
    "onboarding:read": "View onboarding data: uploads, departments, SLA targets",
    "onboarding:write": "Change onboarding data",
}

_READ = ["tenant:read", "team:read", "onboarding:read"]

DEFAULT_ROLES: dict[str, list[str]] = {
    "owner": list(PERMISSIONS),
    "admin": list(PERMISSIONS),
    # Agents get ticket permissions in Stage B; for now they can look around.
    "agent": _READ,
    "viewer": _READ,
}

ROLE_ORDER = ["owner", "admin", "agent", "viewer"]
