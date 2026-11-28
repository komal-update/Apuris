"""Tenant-owned tables added after M2; each has its own isolation tests."""

TABLES: list[str] = [
    "department",
    "department_alias",
    "business_hours",
    "sla_policy",
    "dataset_upload",
    "historical_ticket",
    "onboarding_state",
]
