"""Small pure helpers for aggregating the precomputed KPI rollups."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo


def merge_histograms(rows: list[Any], name: str) -> Counter[int]:
    result: Counter[int] = Counter()
    for row in rows:
        for value, count in (getattr(row, name) or {}).items():
            try:
                result[int(value)] += int(count)
            except (TypeError, ValueError):
                continue
    return result


def percentile(histogram: Counter[int], fraction: float) -> float | None:
    total = sum(histogram.values())
    if not total:
        return None
    target = max(1, int((total - 1) * fraction) + 1)
    accumulated = 0
    for value, count in sorted(histogram.items()):
        accumulated += count
        if accumulated >= target:
            return float(value)
    return float(max(histogram))


def metric_values(rows: list[Any], active_agents: int = 0) -> dict[str, float | int | None]:
    sums = {
        name: sum(int(getattr(row, name, 0) or 0) for row in rows)
        for name in (
            "ticket_created",
            "backlog_delta",
            "first_reply_met",
            "first_reply_breached",
            "resolution_met",
            "resolution_breached",
            "resolved_count",
            "reopened",
            "csat_sum",
            "csat_count",
            "chat_sessions",
            "chat_self_solved",
            "chat_abandoned",
            "model_routed",
            "rerouted",
            "triage",
            "assigned",
        )
    }
    fr_total = sums["first_reply_met"] + sums["first_reply_breached"]
    res_total = sums["resolution_met"] + sums["resolution_breached"]
    chat_total = sums["chat_sessions"]
    resolved = sums["resolved_count"]
    return {
        "tickets_created": sums["ticket_created"],
        "backlog": sums["backlog_delta"],
        "first_reply_median": percentile(merge_histograms(rows, "first_reply_histogram"), 0.5),
        "first_reply_p90": percentile(merge_histograms(rows, "first_reply_histogram"), 0.9),
        "resolution_median": percentile(merge_histograms(rows, "resolution_histogram"), 0.5),
        "resolution_p90": percentile(merge_histograms(rows, "resolution_histogram"), 0.9),
        "first_reply_sla_met": 100 * sums["first_reply_met"] / fr_total if fr_total else None,
        "resolution_sla_met": 100 * sums["resolution_met"] / res_total if res_total else None,
        "sla_breaches": sums["first_reply_breached"] + sums["resolution_breached"],
        "reopened": 100 * sums["reopened"] / resolved if resolved else None,
        "csat_average": sums["csat_sum"] / sums["csat_count"] if sums["csat_count"] else None,
        "csat_response_rate": 100 * sums["csat_count"] / resolved if resolved else None,
        "chat_deflection_rate": 100 * sums["chat_self_solved"] / chat_total if chat_total else None,
        "chats_abandoned": 100 * sums["chat_abandoned"] / chat_total if chat_total else None,
        "ai_routing_accuracy": (
            100 * max(0, sums["model_routed"] - sums["rerouted"]) / sums["model_routed"]
            if sums["model_routed"]
            else None
        ),
        "triage_rate": (
            100 * sums["triage"] / sums["ticket_created"] if sums["ticket_created"] else None
        ),
        "tickets_per_agent": sums["ticket_created"] / active_agents if active_agents else None,
    }


def bucket_key(value: datetime, grain: str, timezone: str = "UTC") -> datetime:
    value = value.astimezone(ZoneInfo(timezone))
    if grain == "hour":
        return value.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
    return value.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def next_bucket(value: datetime, grain: str, timezone: str = "UTC") -> datetime:
    if grain == "hour":
        return value.astimezone(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    local = value.astimezone(ZoneInfo(timezone))
    return (
        (local + timedelta(days=1))
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(UTC)
    )


def percent_change(current: float | int | None, previous: float | int | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return 100 * (float(current) - float(previous)) / abs(float(previous))
