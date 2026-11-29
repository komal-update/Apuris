"""Tenant-owned tables added after M2; each has its own isolation tests."""

TABLES: list[str] = [
    "chat_session",
    "chat_message",
    "nav_step",
    "bot_attempt",
    "ticket_draft",
    "chat_settings",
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
    # M6
    "ticket",
    "ticket_event",
    "ticket_comment",
    "attachment",
    "sla_timer",
    "notification_outbox",
    "domain_event",
    # M8
    "csat_response",
    "notification_preference",
    # M9
    "ml_model",
    "model_version",
    "ml_routing_config",
    "prediction",
    # M10
    "closure_code",
    "feedback_label",
    "saved_view",
    "macro",
    "agent_presence",
    "ticket_link",
    "staff_notification",
    "staff_notification_preference",
    # M11
    "sla_snapshot",
    "sla_risk",
    "escalation_rule",
    "escalation",
    # M12
    "kpi_snapshot_hourly",
    "kpi_snapshot_daily",
    "alert_rule",
    "kpi_alert",
]
