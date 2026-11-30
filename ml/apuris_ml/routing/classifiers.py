"""Supervised classifiers used by the per-tenant routing trainer and ML service."""

from dataclasses import dataclass
from typing import Protocol

import numpy as np
from scipy.optimize import minimize_scalar
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion

from apuris_ml.embed import Embedder
from apuris_ml.routing.zeroshot import Classification, DepartmentProfile
from apuris_ml.text import redact


class SupervisedClassifier(Protocol):
    strategy: str
    temperature: float

    def fit(self, texts: list[str], labels: list[str]) -> None: ...

    def classify(
        self, text: str, profiles: list[DepartmentProfile] | None = None
    ) -> Classification | None: ...

    def calibrate(self, texts: list[str], labels: list[str]) -> float: ...


def _temperature(probabilities: np.ndarray, labels: list[str], classes: np.ndarray) -> float:
    target = np.asarray([int(np.flatnonzero(classes == label)[0]) for label in labels])
    logits = np.log(np.clip(probabilities, 1e-8, 1.0))

    def loss(log_temp: float) -> float:
        scaled = logits / np.exp(log_temp)
        scaled -= scaled.max(axis=1, keepdims=True)
        logsum = np.log(np.exp(scaled).sum(axis=1))
        return float(np.mean(logsum - scaled[np.arange(len(target)), target]))

    result = minimize_scalar(loss, bounds=(-2.3, 2.3), method="bounded")
    return float(np.exp(result.x)) if result.success else 1.0


@dataclass
class TfidfLR:
    strategy: str = "TfidfLR"
    temperature: float = 1.0
    class_weight: str | None = "balanced"

    def __post_init__(self) -> None:
        self.vectorizer = FeatureUnion(
            [
                ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True)),
                (
                    "char",
                    TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=1),
                ),
            ]
        )
        self.model = LogisticRegression(
            class_weight=self.class_weight, max_iter=1000, random_state=42
        )

    def fit(self, texts: list[str], labels: list[str]) -> None:
        cleaned = [redact(text) for text in texts]
        features = self.vectorizer.fit_transform(cleaned)
        self.model.fit(features, labels)

    def _probabilities(self, text: str) -> np.ndarray:
        logits = np.log(
            np.clip(self.model.predict_proba(self.vectorizer.transform([redact(text)])), 1e-8, 1.0)
        )
        logits = logits / self.temperature
        logits -= logits.max(axis=1, keepdims=True)
        values = np.exp(logits)
        return np.asarray(values / values.sum(axis=1, keepdims=True), dtype=np.float64)

    def classify(
        self, text: str, profiles: list[DepartmentProfile] | None = None
    ) -> Classification | None:
        if not text.strip():
            return None
        probabilities = self._probabilities(text)[0]
        best = int(np.argmax(probabilities))
        features = self.vectorizer.transform([redact(text)])
        coefficients = self.model.coef_[best]
        if len(self.model.classes_) == 2 and best == 0:
            coefficients = -coefficients
        contributions = np.asarray(features.multiply(coefficients).toarray())[0]
        names = self.vectorizer.get_feature_names_out()
        terms = [
            str(names[i]).split("__", 1)[-1]
            for i in np.argsort(-contributions)[:5]
            if contributions[i] > 0
        ]
        return Classification(str(self.model.classes_[best]), float(probabilities[best]), terms)

    def calibrate(self, texts: list[str], labels: list[str]) -> float:
        if not texts or len(set(labels)) < 2:
            self.temperature = 1.0
            return self.temperature
        probs = self.model.predict_proba(self.vectorizer.transform([redact(t) for t in texts]))
        self.temperature = _temperature(probs, labels, self.model.classes_)
        return self.temperature


@dataclass
class EmbedLR:
    embedder: Embedder | None
    strategy: str = "EmbedLR"
    temperature: float = 1.0
    class_weight: str | None = "balanced"

    def __post_init__(self) -> None:
        self.model = LogisticRegression(
            class_weight=self.class_weight, max_iter=1000, random_state=42
        )

    def __getstate__(self) -> dict[str, object]:
        state = self.__dict__.copy()
        state["embedder"] = None
        return state

    def _embedder(self) -> Embedder:
        if self.embedder is None:
            raise RuntimeError("The serving process must attach its configured embedder")
        return self.embedder

    def fit(self, texts: list[str], labels: list[str]) -> None:
        self.model.fit(self._embedder().embed([redact(text) for text in texts]), labels)

    def _features(self, text: str) -> np.ndarray:
        return self._embedder().embed([redact(text)])

    def _probabilities(self, text: str) -> np.ndarray:
        probabilities = np.clip(self.model.predict_proba(self._features(text)), 1e-8, 1.0)
        logits = np.log(probabilities) / self.temperature
        logits -= logits.max(axis=1, keepdims=True)
        values = np.exp(logits)
        return np.asarray(values / values.sum(axis=1, keepdims=True), dtype=np.float64)

    def classify(
        self, text: str, profiles: list[DepartmentProfile] | None = None
    ) -> Classification | None:
        if not text.strip():
            return None
        probabilities = self._probabilities(text)[0]
        best = int(np.argmax(probabilities))
        words = [word for word in redact(text).lower().split() if len(word) > 3 and word.isalpha()]
        if words:
            vectors = self._embedder().embed(words)
            scores = vectors @ self.model.coef_[best]
            terms = [words[i] for i in np.argsort(-scores, kind="stable")[:5]]
        else:
            terms = []
        return Classification(str(self.model.classes_[best]), float(probabilities[best]), terms)

    def calibrate(self, texts: list[str], labels: list[str]) -> float:
        if not texts or len(set(labels)) < 2:
            self.temperature = 1.0
            return self.temperature
        probs = self.model.predict_proba(self._embedder().embed([redact(t) for t in texts]))
        self.temperature = _temperature(probs, labels, self.model.classes_)
        return self.temperature
