"""Default names for tree nodes, without an LLM.

* `class_tfidf()` is c-TF-IDF (as in BERTopic): each cluster's tickets are treated as
  one document, and a term scores high when it is frequent in that cluster and rare
  across clusters.
* `leaf_title()` turns the keywords into a readable title by picking the customer's own
  words: the ticket subject that covers the most keyword weight. When the tickets have
  no subjects it falls back to the keywords themselves.
* `parent_title()` names a group or category from its keywords, or from the department
  most of its tickets went to.
"""

import math
import re
from collections import Counter
from collections.abc import Sequence

import numpy as np
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, CountVectorizer

# Words that say nothing about the issue: support boilerplate, redaction placeholders and
# common Hinglish function words.
EXTRA_STOP_WORDS = {
    "email",
    "phone",
    "url",
    "id",
    "number",
    "please",
    "pls",
    "plz",
    "help",
    "hi",
    "hello",
    "hey",
    "team",
    "support",
    "thanks",
    "thank",
    "ref",
    "order",
    "issue",
    "problem",
    "hai",
    "ho",
    "ka",
    "ki",
    "ke",
    "ko",
    "se",
    "par",
    "nahi",
    "kar",
    "kiya",
    "bhi",
    "mujhe",
    "mera",
    "meri",
    "raha",
    "rahi",
    "jata",
    "gaya",
    "aur",
    "toh",
    "ek",
    "baar",
    "hoon",
    "hain",
}
STOP_WORDS = sorted(ENGLISH_STOP_WORDS | EXTRA_STOP_WORDS)
_WORD_PATTERN = r"(?u)\b[^\W\d_][^\W_]+\b"


def class_tfidf(
    docs_by_class: Sequence[Sequence[str]], top_n: int = 8, extra_stop_words: Sequence[str] = ()
) -> list[list[tuple[str, float]]]:
    """Top (term, score) pairs per class, best first."""
    if not docs_by_class:
        return []
    joined = [" ".join(docs) for docs in docs_by_class]
    vectorizer = CountVectorizer(
        stop_words=sorted(set(STOP_WORDS) | {w.lower() for w in extra_stop_words}),
        ngram_range=(1, 2),
        token_pattern=_WORD_PATTERN,
        lowercase=True,
        min_df=1,
    )
    try:
        counts = vectorizer.fit_transform(joined).toarray().astype(np.float64)
    except ValueError:  # every document was empty or stop words only
        return [[] for _ in docs_by_class]
    terms = vectorizer.get_feature_names_out()
    totals = counts.sum(axis=1, keepdims=True)
    totals[totals == 0] = 1.0
    tf = counts / totals
    avg_words = counts.sum() / max(1, len(joined))
    term_freq = counts.sum(axis=0)
    idf = np.log(1 + avg_words / np.maximum(term_freq, 1))
    scores = tf * idf
    out: list[list[tuple[str, float]]] = []
    for row in scores:
        order = np.argsort(-row, kind="stable")[: top_n * 3]
        picked: list[tuple[str, float]] = []
        for i in order:
            if row[i] <= 0:
                break
            term = str(terms[i])
            # Skip a unigram already covered by a better-scoring bigram, and vice versa.
            if any(term in p or p in term for p, _ in picked):
                continue
            picked.append((term, float(row[i])))
            if len(picked) == top_n:
                break
        out.append(picked)
    return out


_WORDS_RE = re.compile(r"[^\W_]+", re.UNICODE)
_PLACEHOLDER_RE = re.compile(r"\[(?:email|phone|url|id|number)\]")


def _clean_phrase(text: str) -> str:
    text = _PLACEHOLDER_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" .,:;-!?")
    return text[:1].upper() + text[1:] if text else text


def keywords_title(keywords: Sequence[tuple[str, float]], words: int = 3) -> str:
    picked = [k for k, _ in keywords[:words]]
    if not picked:
        return "Other questions"
    return _clean_phrase(", ".join(picked))


def leaf_title(
    subjects: Sequence[str],
    keywords: Sequence[tuple[str, float]],
    max_words: int = 8,
    taken: set[str] | None = None,
) -> str:
    """The subject line that best matches the keywords, in the customer's own words.

    Titles in `taken` are skipped (and the result is added), so siblings never share one.
    """
    taken = taken if taken is not None else set()
    weights = dict(keywords)
    counts = Counter(_clean_phrase(s) for s in subjects if s and s.strip())
    best: tuple[float, str] | None = None
    for phrase, freq in counts.items():
        if phrase.casefold() in taken:
            continue
        tokens = [t.lower() for t in _WORDS_RE.findall(phrase)]
        if not tokens or len(tokens) > max_words:
            continue
        text = " ".join(tokens)
        coverage = sum(w for k, w in weights.items() if re.search(rf"\b{re.escape(k)}\b", text))
        if coverage <= 0:
            continue
        # Prefer common phrasings; prefer short ones a little.
        score = coverage * math.log1p(freq) / (1 + 0.05 * len(tokens))
        if (
            best is None
            or score > best[0] + 1e-12
            or (abs(score - best[0]) < 1e-12 and phrase < best[1])
        ):
            best = (score, phrase)
    title = best[1] if best else keywords_title(keywords)
    if title.casefold() in taken:
        title = keywords_title(keywords)
    base, n = title, 2
    while title.casefold() in taken:
        title = f"{base} ({n})"
        n += 1
    taken.add(title.casefold())
    return title


def first_sentence(text: str, limit: int = 160) -> str:
    """A short description taken from a ticket body."""
    cleaned = _PLACEHOLDER_RE.sub("", text or "")
    sentence = re.split(r"(?<=[.!?])\s+", cleaned.strip(), maxsplit=1)[0]
    sentence = re.sub(r"\s+", " ", sentence).strip()
    if len(sentence) > limit:
        sentence = sentence[: limit - 1].rsplit(" ", 1)[0] + "…"
    return sentence


def parent_title(
    keywords: Sequence[tuple[str, float]],
    department: str | None = None,
    department_share: float = 0.0,
    taken: set[str] | None = None,
    threshold: float = 0.6,
) -> str:
    """A department name when one clearly dominates, else the top two keywords."""
    taken = taken or set()
    if department and department_share >= threshold and department not in taken:
        return department
    words = [k for k, _ in keywords if len(k) > 2][:2]
    if not words:
        return "Other questions"
    title = _clean_phrase(" & ".join(words))
    return title if title not in taken else f"{title} ({len(taken) + 1})"


def slugify(text: str, taken: set[str] | None = None, limit: int = 60) -> str:
    """URL slug, unique within `taken` (which is updated)."""
    import unicodedata

    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:limit].strip("-") or "topic"
    slug = base
    n = 2
    if taken is not None:
        while slug in taken:
            slug = f"{base}-{n}"
            n += 1
        taken.add(slug)
    return slug


def naming_subject(subject: str | None) -> str:
    """A ticket subject made safe for use as a title (redacted, no "Re:" prefixes)."""
    from apuris_ml.text import redact

    text = re.sub(r"^\s*(?:(?:re|fwd?|aw)\s*:\s*)+", "", subject or "", flags=re.IGNORECASE)
    return redact(text).strip()


def strip_subject(text: str, subject: str | None) -> str:
    """The body part of a `clean_ticket()` string (which starts with "<subject>. ")."""
    prefix = naming_subject(subject).rstrip(".")
    if prefix and text.startswith(prefix):
        return text[len(prefix) :].lstrip(". ")
    return text
