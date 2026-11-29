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
    "issue_tree:read": "View the issue tree, its versions and sample tickets",
    "issue_tree:write": "Generate, edit and publish the issue tree",
    "kb:read": "View knowledge-base articles",
    "kb:write": "Create, edit and publish knowledge-base articles",
    "ticket:read": "View tickets, their conversation and attachments",
    "ticket:write": "Reply to, assign, route and change the status of tickets",
}

_READ = ["tenant:read", "team:read", "onboarding:read", "issue_tree:read", "kb:read"]

DEFAULT_ROLES: dict[str, list[str]] = {
    "owner": list(PERMISSIONS),
    "admin": list(PERMISSIONS),
    "lead": [*_READ, "ticket:read", "ticket:write"],
    "agent": [*_READ, "ticket:read", "ticket:write"],
    "viewer": [*_READ, "ticket:read"],
}

ROLE_ORDER = ["owner", "admin", "lead", "agent", "viewer"]
