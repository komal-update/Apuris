"""Bounded, source-grounded optional LLM calls for the assistant."""

import asyncio
import re
from collections.abc import Sequence

from apuris_ml.llm import get_llm
from apuris_ml.text import redact

_INJECTION = re.compile(
    r"ignore (?:all |the |your |previous )*(?:instructions|rules|prompts)|"
    r"(?:reveal|print|show|repeat).{0,30}(?:system prompt|instructions|api key)|"
    r"\b(?:jailbreak|developer mode|pretend you are|act as)\b",
    re.I,
)
_REFUND_PROMISE = re.compile(
    r"\b(?:we(?:'ll| will)|guaranteed|automatically|in full)\b.{0,45}\brefund"
    r"|\brefund\w*\s+in full\b",
    re.I,
)

REFUSAL = "I can help with this company's product and published support information."
HANDOFF = "I couldn't answer that here. I can pass your question to the support team."
DETAIL_ADDED = "I'll add that to your ticket."


def injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def refund_promise(text: str) -> bool:
    return bool(_REFUND_PROMISE.search(text.replace("\u2019", "'")))


async def summarize(messages: Sequence[str]) -> str | None:
    llm = get_llm()
    if not llm.enabled:
        return None
    quoted = [redact(message) for message in messages if not injection(message)]
    if not quoted:
        return None
    try:
        result = await asyncio.wait_for(asyncio.to_thread(llm.summarize_support, quoted), 2)
    except Exception:
        return None
    return (
        redact(result) if result and not refund_promise(result) and not injection(result) else None
    )


def can_answer(text: str) -> bool:
    return "?" in text and get_llm().enabled


async def answer(
    question: str, articles: dict[str, str], steps: list[str]
) -> tuple[str, list[str]]:
    if injection(question):
        return REFUSAL, []
    llm = get_llm()
    if not llm.enabled or "?" not in question:
        return DETAIL_ADDED, []
    if not articles:
        return HANDOFF, []
    try:
        source = await asyncio.wait_for(
            asyncio.to_thread(
                llm.find_support_quote,
                redact(question),
                articles,
                [redact(step) for step in steps],
            ),
            2,
        )
    except Exception:
        return HANDOFF, []
    if source and source.article_id in articles:
        excerpt = source.excerpt.strip()
        if (
            12 <= len(excerpt) <= 600
            and excerpt in articles[source.article_id]
            and not (refund_promise(excerpt) or injection(excerpt))
        ):
            return redact(excerpt), [source.article_id]
    return HANDOFF, []
