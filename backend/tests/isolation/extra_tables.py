"""Tenant-owned tables added after M2; each has its own isolation tests."""

TABLES: list[str] = [
    "department",
    "department_alias",
    "business_hours",
    "sla_policy",
    "dataset_upload",
    "historical_ticket",
    "onboarding_state",
    # M4
    "issue_tree_version",
    "issue_node",
    "resolution_step",
    "kb_article",
    "issue_node_ticket",
    "job_run",
    # M5
    "search_document",
    "help_event",
]
