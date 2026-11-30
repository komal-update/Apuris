"""Department routing without labelled examples."""

from dataclasses import dataclass
from typing import Protocol, cast

import numpy as np
from scipy.optimize import minimize_scalar

from apuris_ml.embed import Embedder
from apuris_ml.text import redact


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
        self, text: str, profiles: list[DepartmentProfile] | None = None
    ) -> Classification | None: ...


@dataclass
class ZeroShot:
    embedder: Embedder
    temperature: float = 0.08

    def _scores(self, text: str, profiles: list[DepartmentProfile]) -> np.ndarray:
        return cast(np.ndarray, self._batch_scores([text], profiles)[0])

    def _batch_scores(self, texts: list[str], profiles: list[DepartmentProfile]) -> np.ndarray:
        vectors = self.embedder.embed(
            [*(redact(text) for text in texts), *(redact(profile.text) for profile in profiles)]
        )
        query_vectors = vectors[: len(texts)]
        profile_vectors = vectors[len(texts) :]
        return np.asarray(query_vectors @ profile_vectors.T, dtype=np.float32)

    def calibrate(
        self, texts: list[str], labels: list[str], profiles: list[DepartmentProfile]
    ) -> float:
        if not texts or len(profiles) < 2:
            return self.temperature
        label_index = {profile.label: index for index, profile in enumerate(profiles)}
        valid = [
            (text, label_index[label])
            for text, label in zip(texts, labels, strict=True)
            if label in label_index
        ]
        if not valid:
            return self.temperature
        scores = self._batch_scores([text for text, _ in valid], profiles)
        rows = list(zip(scores, [target for _, target in valid], strict=True))

        def loss(log_temperature: float) -> float:
            temperature = float(np.exp(log_temperature))
            values = []
            for scores, target in rows:
                logits = (scores - scores.max()) / temperature
                logsum = float(np.log(np.exp(logits).sum()))
                values.append(logsum - float(logits[target]))
            return float(np.mean(values))

        result = minimize_scalar(loss, bounds=(-4.0, 0.0), method="bounded")
        if result.success:
            self.temperature = float(np.exp(result.x))
        return self.temperature

    def classify(
        self, text: str, profiles: list[DepartmentProfile] | None = None
    ) -> Classification | None:
        if not profiles or not text.strip():
            return None
        scores = self._scores(text, profiles)
        best = int(np.argmax(scores))
        logits = (scores - scores.max()) / self.temperature
        probabilities = np.exp(logits)
        confidence = float(probabilities[best] / probabilities.sum())
        words = sorted(set(redact(profiles[best].text).lower().split()))
        words = [w.strip(".,:;!?") for w in words if w.isalpha() and len(w) > 3]
        if words:
            query_vector = self.embedder.embed([redact(text)])[0]
            proximity = self.embedder.embed(words) @ query_vector
            words = [words[int(i)] for i in np.argsort(-proximity, kind="stable")[:5]]
        return Classification(profiles[best].label, confidence, words)
