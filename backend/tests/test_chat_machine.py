"""The same set of actions maps to the same transitions for any tenant or LLM."""

import pytest

from app.services.chat_machine import Move, match_result, move


@pytest.mark.parametrize(
    ("state", "action", "remaining", "expected"),
    [
        ("GREETING", "text", 0, Move("MATCHING", "search")),
        ("MATCHING", "text", 0, Move("MATCHING", "search")),
        ("CLARIFY", "text", 0, Move("MATCHING", "search")),
        ("CLARIFY", "category", 0, Move("MATCHING", "category")),
        ("GREETING", "issue", 1, Move("STEPS", "step")),
        ("MATCHING", "issue", 1, Move("STEPS", "step")),
        ("CLARIFY", "issue", 1, Move("STEPS", "step")),
        ("MATCHING", "issue", 0, Move("DRAFT", "draft")),
        ("GREETING", "else", 0, Move("DRAFT", "draft")),
        ("MATCHING", "else", 0, Move("DRAFT", "draft")),
        ("CLARIFY", "else", 0, Move("DRAFT", "draft")),
        ("STEPS", "failed", 1, Move("STEPS", "step")),
        ("STEPS", "failed", 0, Move("DRAFT", "draft")),
        ("STEPS", "fixed", 0, Move("SOLVED", "solved")),
        ("STEPS", "text", 0, Move("STEPS", "detail")),
        ("DRAFT", "text", 0, Move("DRAFT", "detail")),
        ("DRAFT", "confirm", 0, Move("SENT", "send")),
        ("SOLVED", "rate", 0, Move("SOLVED", "rate")),
        ("GREETING", "idle", 0, Move("ABANDONED", "abandon")),
        ("MATCHING", "idle", 0, Move("ABANDONED", "abandon")),
        ("CLARIFY", "idle", 0, Move("ABANDONED", "abandon")),
        ("STEPS", "idle", 0, Move("ABANDONED", "abandon")),
        ("DRAFT", "idle", 0, Move("ABANDONED", "abandon")),
        ("SENT", "idle", 0, None),
        ("SOLVED", "idle", 0, None),
        ("ABANDONED", "idle", 0, None),
        ("GREETING", "fixed", 0, None),
        ("STEPS", "confirm", 0, None),
        ("DRAFT", "issue", 1, None),
        ("SOLVED", "text", 0, None),
        ("SENT", "confirm", 0, None),
        ("ABANDONED", "text", 0, None),
    ],
)
def test_transitions(state, action, remaining, expected):
    assert move(state, action, remaining) == expected


@pytest.mark.parametrize(
    ("score", "clarified", "expected"),
    [
        (0.18, False, Move("MATCHING", "suggest")),
        (0.8, True, Move("MATCHING", "suggest")),
        (0.17, False, Move("CLARIFY", "categories")),
        (None, False, Move("CLARIFY", "categories")),
        (0.17, True, Move("DRAFT", "draft")),
        (None, True, Move("DRAFT", "draft")),
    ],
)
def test_low_score_prompts_only_one_clarification(score, clarified, expected):
    assert match_result(score, 0.18, clarified) == expected
