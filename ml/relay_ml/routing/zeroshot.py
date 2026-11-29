"""Department routing without labelled examples."""

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from relay_ml.embed import Embedder
from relay_ml.text import redact


@dataclass(frozen=True)
class DepartmentProfile:
    label: str
    text: str


@dataclass(frozen=True)
class Classification:
    label: str
    confidence: float
    terms: list[str]


class Classifier(Protocol):
    def classify(
        self, text: str, profiles: list[DepartmentProfile]
    ) -> Classification | None: ...


@dataclass
class ZeroShot:
    embedder: Embedder
    temperature: float = 0.08

    def classify(
        self, text: str, profiles: list[DepartmentProfile]
    ) -> Classification | None:
        if not profiles or not text.strip():
            return None
        vectors = self.embedder.embed(
            [redact(text), *(redact(p.text) for p in profiles)]
        )
        scores = vectors[1:] @ vectors[0]
        best = int(np.argmax(scores))
        logits = (scores - scores[best]) / self.temperature
        probabilities = np.exp(logits)
        confidence = float(probabilities[best] / probabilities.sum())
        words = sorted(set(redact(profiles[best].text).lower().split()))
        words = [w.strip(".,:;!?") for w in words if w.isalpha() and len(w) > 3]
        if words:
            proximity = self.embedder.embed(words) @ vectors[0]
            words = [words[int(i)] for i in np.argsort(-proximity, kind="stable")[:5]]
        return Classification(profiles[best].label, confidence, words)
