"""Chat flow decisions. The caller supplies the results of search and storage."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Move:
    state: str
    effect: str


def match_result(best_score: float | None, threshold: float, clarified: bool) -> Move:
    if best_score is not None and best_score >= threshold:
        return Move("MATCHING", "suggest")
    if not clarified:
        return Move("CLARIFY", "categories")
    return Move("DRAFT", "draft")


def move(state: str, action: str, remaining: int = 0) -> Move | None:
    if action == "idle" and state in {
        "GREETING",
        "MATCHING",
        "CLARIFY",
        "STEPS",
        "DRAFT",
    }:
        return Move("ABANDONED", "abandon")
    if action == "issue" and state in {"GREETING", "MATCHING", "CLARIFY"}:
        return Move("STEPS", "step") if remaining else Move("DRAFT", "draft")
    if action == "else" and state in {"GREETING", "MATCHING", "CLARIFY"}:
        return Move("DRAFT", "draft")
    if state == "STEPS" and action == "fixed":
        return Move("SOLVED", "solved")
    if state == "STEPS" and action == "failed":
        return Move("STEPS", "step") if remaining else Move("DRAFT", "draft")
    return {
        ("GREETING", "text"): Move("MATCHING", "search"),
        ("MATCHING", "text"): Move("MATCHING", "search"),
        ("CLARIFY", "text"): Move("MATCHING", "search"),
        ("CLARIFY", "category"): Move("MATCHING", "category"),
        ("STEPS", "text"): Move("STEPS", "detail"),
        ("DRAFT", "text"): Move("DRAFT", "detail"),
        ("DRAFT", "confirm"): Move("SENT", "send"),
        ("SOLVED", "rate"): Move("SOLVED", "rate"),
    }.get((state, action))
