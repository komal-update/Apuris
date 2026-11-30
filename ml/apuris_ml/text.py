"""Ticket text cleaning.

`redact()` removes personal and transactional details (emails, phone numbers, URLs,
order and reference IDs, card-like numbers). It is deliberately standalone: the same
function will scrub chat transcripts and model training data later, so keep it free of
anything ticket-specific.

`clean_ticket()` builds the text the clustering pipeline embeds: subject plus body, with
quoted replies, signatures and greetings removed, then redacted and whitespace-collapsed.
"""

import re

# Placeholders are bracketed words so they survive tokenisation but carry no signal
# that distinguishes one ticket from another.
EMAIL = "[email]"
PHONE = "[phone]"
URL = "[url]"
ORDER_ID = "[id]"
NUMBER = "[number]"

_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_URL_RE = re.compile(r"\b(?:https?://|www\.)[^\s<>()\"']+", re.IGNORECASE)
# IDs: two or more letters, optional separator, four or more digits (TW-123456,
# ORD12345, INV/2024/0001), or long digit runs with a # prefix.
_ID_RE = re.compile(
    r"(?:\b[A-Z]{2,6}[-_/#]?\d[\d/-]{3,}\b)|(?:#\d{4,}\b)|(?:\b\d{6,}[A-Z]{0,3}\b)", re.IGNORECASE
)
# Card-like numbers: 13-19 digits, optionally grouped by spaces or dashes.
_CARD_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
# Phone numbers: optional +country code, then 7-15 digits with common separators.
_PHONE_RE = re.compile(r"(?:(?<!\w)\+\d{1,3}[\s.-]?)?(?:\(?\d{2,5}\)?[\s.-]?){2,4}\d{3,5}(?!\w)")


def redact(text: str) -> str:
    """Replace emails, URLs, card numbers, phone numbers and order/reference IDs.

    The order matters: URLs and emails first (they contain digits and dots), then
    long digit runs, so a phone number is never half-eaten by the ID pattern.
    """
    if not text:
        return ""
    text = _URL_RE.sub(URL, text)
    text = _EMAIL_RE.sub(EMAIL, text)
    text = _CARD_RE.sub(NUMBER, text)
    text = _ID_RE.sub(ORDER_ID, text)
    text = _PHONE_RE.sub(PHONE, text)
    return text


# A line that starts a quoted reply ("On Mon, 3 Jun 2024 at 10:12, X wrote:", "From: ...",
# "-----Original Message-----"): everything from there on is dropped.
_QUOTE_START_RE = re.compile(
    r"^\s*(?:On\s.{0,120}\swrote:|From:\s|-{2,}\s*Original Message\s*-{2,}|_{5,}|Sent:\s)",
    re.IGNORECASE | re.MULTILINE,
)
# Signature delimiters and sign-offs: drop the line and everything after it.
_SIGNATURE_RE = re.compile(
    r"^\s*(?:--\s*$|(?:thanks|thank you|thanks a lot|regards|best regards|kind regards|best|"
    r"cheers|sincerely|warm regards|dhanyavaad|shukriya)[,.!]?\s*$|sent from my\s.+$)",
    re.IGNORECASE | re.MULTILINE,
)
_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|dear|hii+|namaste)\b[^,.!\n]{0,30}[,.!]\s*", re.IGNORECASE
)
_QUOTED_LINE_RE = re.compile(r"^\s*>.*$", re.MULTILINE)
_SPACE_RE = re.compile(r"\s+")


def strip_reply_noise(body: str) -> str:
    """Remove quoted replies, signatures and a leading greeting from an email body."""
    if not body:
        return ""
    match = _QUOTE_START_RE.search(body)
    if match:
        body = body[: match.start()]
    body = _QUOTED_LINE_RE.sub("", body)
    match = _SIGNATURE_RE.search(body)
    if match:
        body = body[: match.start()]
    return _GREETING_RE.sub("", body, count=1)


def clean_ticket(subject: str | None, body: str | None) -> str:
    """Subject and body as one redacted, single-spaced string ("" if nothing is left)."""
    parts = [(subject or "").strip(), strip_reply_noise(body or "").strip()]
    text = ". ".join(p.rstrip(".") for p in parts if p)
    return _SPACE_RE.sub(" ", redact(text)).strip()


_WORD_RE = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
_PLACEHOLDER_RE = re.compile(r"\[(?:email|phone|url|id|number)\]")


def is_near_empty(text: str, min_words: int = 3) -> bool:
    """True when fewer than `min_words` real words remain (placeholders don't count)."""
    return len(_WORD_RE.findall(_PLACEHOLDER_RE.sub(" ", text))) < min_words
