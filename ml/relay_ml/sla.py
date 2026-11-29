"""Business-time arithmetic shared by SLA training and replay tools."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import precision_score, recall_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def add_business_minutes(
    start: datetime,
    minutes: int,
    *,
    timezone: str,
    weekly_schedule: dict[str, list[dict[str, str]]],
    holidays: set[date] | None = None,
) -> datetime:
    """Add scheduled minutes, advancing in UTC so DST gaps/folds consume real time."""
    if minutes < 0:
        raise ValueError("minutes must be non-negative")
    if start.tzinfo is None:
        raise ValueError("start must be timezone-aware")
    if minutes == 0:
        return start
    try:
        zone = ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown time zone: {timezone}") from exc
    holiday_dates = holidays or set()
    current = start.astimezone(UTC)
    remaining = timedelta(minutes=minutes)
    # Protect against malformed/empty schedules causing an infinite loop.
    max_minutes = 60 * 24 * 366 * 5
    for _ in range(max_minutes):
        local = current.astimezone(zone)
        is_open = local.date() not in holiday_dates and _minute_is_open(local, weekly_schedule)
        boundary = current.replace(second=0, microsecond=0) + timedelta(minutes=1)
        chunk = min(remaining, boundary - current)
        if is_open:
            remaining -= chunk
            if remaining <= timedelta(0):
                return current + chunk
        current += chunk
    raise ValueError("schedule has no reachable business time in the next five years")


def business_minutes_between(
    start: datetime,
    end: datetime,
    *,
    timezone: str,
    weekly_schedule: dict[str, list[dict[str, str]]],
    holidays: set[date] | None = None,
) -> int:
    if end <= start:
        return 0
    # Count full elapsed minutes by measuring the addition inverse on minute ticks.
    try:
        zone = ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown time zone: {timezone}") from exc
    holiday_dates = holidays or set()
    current = start.astimezone(UTC)
    end_utc = end.astimezone(UTC)
    seconds = 0.0
    while current < end_utc:
        local = current.astimezone(zone)
        boundary = current.replace(second=0, microsecond=0) + timedelta(minutes=1)
        chunk = min(end_utc, boundary) - current
        if local.date() not in holiday_dates and _minute_is_open(local, weekly_schedule):
            seconds += chunk.total_seconds()
        current += chunk
    return int(seconds // 60)


def _minute_is_open(local: datetime, schedule: dict[str, list[dict[str, str]]]) -> bool:
    weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    day = weekdays[local.weekday()]
    previous = weekdays[(local.weekday() - 1) % 7]
    minute = local.hour * 60 + local.minute
    for interval in schedule.get(day, []):
        begin = _clock_minute(interval["start"])
        finish = _clock_minute(interval["end"])
        if finish > begin and begin <= minute < finish:
            return True
    # An end at or before start means the interval continues into the next day.
    for interval in schedule.get(previous, []):
        begin = _clock_minute(interval["start"])
        finish = _clock_minute(interval["end"])
        if finish <= begin and minute < finish:
            return True
    return False


def _clock_minute(value: str) -> int:
    if value == "24:00":
        return 24 * 60
    parsed = time.fromisoformat(value)
    return parsed.hour * 60 + parsed.minute


def holiday_dates(values: list[dict[str, str]] | list[str]) -> set[date]:
    return {
        date.fromisoformat(value if isinstance(value, str) else value["date"]) for value in values
    }


RISK_FEATURES = (
    "priority",
    "minutes_remaining",
    "fraction_used",
    "routing_confidence",
    "reopens",
    "department_load",
    "online_agent_load",
    "department_breach_rate_7d",
    "hour",
    "weekday",
    "text_length",
    "sentiment",
    "customer_tier",
    "channel",
    "issue_node",
    "department",
)


def train_risk_models(rows: list[dict[str, Any]], *, high_threshold: float = 0.7) -> dict[str, Any]:
    """Fit calibrated LR and gradient boosting models using chronological holdout."""
    if len(rows) < 20:
        raise ValueError("at least 20 timestamped snapshots are required")
    ordered = sorted(rows, key=lambda row: row.get("ticket_at", row["at"]))
    ticket_order: list[str] = []
    for row in ordered:
        ticket_id = str(row.get("ticket_id", row["at"]))
        if ticket_id not in ticket_order:
            ticket_order.append(ticket_id)
    split = max(1, int(len(ticket_order) * 0.85))
    training_tickets = set(ticket_order[:split])
    train = [row for row in ordered if str(row.get("ticket_id", row["at"])) in training_tickets]
    test = [row for row in ordered if str(row.get("ticket_id", row["at"])) not in training_tickets]
    x_train = np.asarray([[float(row.get(k, 0)) for k in RISK_FEATURES] for row in train])
    y_train = np.asarray([int(row["breached"]) for row in train])
    x_test = np.asarray([[float(row.get(k, 0)) for k in RISK_FEATURES] for row in test])
    y_test = np.asarray([int(row["breached"]) for row in test])
    if len(set(y_train)) < 2 or len(set(y_test)) < 2:
        raise ValueError("chronological split must contain both breached and non-breached rows")
    candidates = {
        "logistic_regression": make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)),
        "hist_gradient_boosting": HistGradientBoostingClassifier(
            max_iter=150, l2_regularization=0.2
        ),
    }
    output: dict[str, Any] = {}
    for name, estimator in candidates.items():
        calibrated = CalibratedClassifierCV(estimator=estimator, method="sigmoid", cv=3)
        calibrated.fit(x_train, y_train)
        probability = calibrated.predict_proba(x_test)[:, 1]
        high = probability >= high_threshold
        metrics: dict[str, Any] = {
            "auc": float(roc_auc_score(y_test, probability)),
            "high_precision": float(precision_score(y_test, high, zero_division=0)),
            "high_recall": float(recall_score(y_test, high, zero_division=0)),
            "high_threshold": high_threshold,
            "train_rows": len(train),
            "test_rows": len(test),
            "features": list(RISK_FEATURES),
        }
        metrics.update(evaluate_risk_model(calibrated, test, high_threshold=high_threshold))
        output[name] = {"model": calibrated, "metrics": metrics}
    return output


def baseline_risk_score(features: dict[str, float]) -> float:
    """Deterministic logistic fallback used before a tenant has enough history."""
    used = max(0.0, min(1.0, features.get("fraction_used", 0.0)))
    priority = features.get("priority", 1.0)
    remaining = max(0.0, features.get("minutes_remaining", 0.0))
    confidence = max(0.0, min(1.0, features.get("routing_confidence", 0.5)))
    z = -2.4 + 3.2 * used + 0.012 * priority
    z += 0.0008 * max(0.0, 180 - remaining) + 0.18 * (1.0 - confidence)
    return float(1 / (1 + np.exp(-z)))


def evaluate_risk_model(
    model: Any, rows: list[dict[str, Any]], *, high_threshold: float = 0.7
) -> dict[str, float]:
    """Report classification, 60-minute warning coverage and warning lead time."""
    ordered = sorted(rows, key=lambda row: row["at"])
    x = np.asarray([[float(row.get(key, 0)) for key in RISK_FEATURES] for row in ordered])
    labels = np.asarray([int(row["breached"]) for row in ordered])
    probabilities = model.predict_proba(x)[:, 1]
    high = probabilities >= high_threshold
    ticket_earliest: dict[str, float] = {}
    eligible_tickets: set[str] = set()
    for row, flagged in zip(ordered, high, strict=True):
        if not row["breached"]:
            continue
        ticket_id = str(row["ticket_id"])
        deadline = row.get("deadline")
        if deadline is None:
            continue
        lead_minutes = (deadline - row["at"]).total_seconds() / 60
        eligible_tickets.add(ticket_id)
        if flagged:
            ticket_earliest[ticket_id] = max(ticket_earliest.get(ticket_id, 0.0), lead_minutes)
    early = [lead for lead in ticket_earliest.values() if lead >= 60]
    breached_tickets = len(eligible_tickets)
    baseline_flag = np.asarray([float(row.get("fraction_used", 0)) >= 0.75 for row in ordered])
    return {
        "auc": float(roc_auc_score(labels, probabilities)),
        "high_precision": float(precision_score(labels, high, zero_division=0)),
        "high_recall": float(recall_score(labels, high, zero_division=0)),
        "g5_share": float(len(early) / breached_tickets) if breached_tickets else 0.0,
        "median_warning_lead_minutes": (
            float(np.median(list(ticket_earliest.values()))) if ticket_earliest else 0.0
        ),
        "time_used_75_precision": float(precision_score(labels, baseline_flag, zero_division=0)),
        "time_used_75_recall": float(recall_score(labels, baseline_flag, zero_division=0)),
    }
