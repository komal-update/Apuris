"""Time-aware, per-tenant training and evaluation helpers for routing classifiers."""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, recall_score

from relay_ml.embed import Embedder
from relay_ml.routing.classifiers import EmbedLR, SupervisedClassifier, TfidfLR
from relay_ml.routing.zeroshot import DepartmentProfile, ZeroShot

MIN_LABELLED_FOR_SUPERVISED = 500
TEST_FRACTION = 0.15


@dataclass(frozen=True)
class RoutingExample:
    text: str
    label: str
    at: datetime
    priority: str | None = None
    example_id: str | None = None


@dataclass(frozen=True)
class Split:
    train: list[RoutingExample]
    test: list[RoutingExample]


def dedupe_embeddings(
    examples: list[RoutingExample], embedder: Embedder, decimals: int = 2
) -> list[RoutingExample]:
    """Keep the newest member of each quantized embedding neighborhood.

    Quantization creates stable groups for near-identical texts without an O(n²)
    pairwise-distance matrix; the coarseness errs toward removing duplicates.
    """
    if not examples:
        return []
    ordered = sorted(examples, key=lambda row: (row.at, row.example_id or ""))
    vectors = embedder.embed([row.text for row in ordered])
    latest: dict[bytes, tuple[RoutingExample, int]] = {}
    for row, vector in zip(ordered, vectors, strict=True):
        quantized = np.rint(vector * (10**decimals)).astype(np.int16)
        key = quantized.tobytes()
        latest[key] = (row, 0)
    return sorted((row for row, _ in latest.values()), key=lambda row: row.at)


def split_by_time(
    examples: list[RoutingExample], test_fraction: float = TEST_FRACTION
) -> Split:
    """Hold out each class's newest examples to preserve time order and class coverage."""
    by_label: dict[str, list[RoutingExample]] = {}
    for row in sorted(examples, key=lambda item: (item.at, item.example_id or "")):
        by_label.setdefault(row.label, []).append(row)
    train: list[RoutingExample] = []
    test: list[RoutingExample] = []
    for rows in by_label.values():
        count = round(len(rows) * test_fraction)
        if len(rows) > 1:
            count = max(1, count)
        count = min(count, max(0, len(rows) - 1))
        if count:
            train.extend(rows[:-count])
            test.extend(rows[-count:])
        else:
            train.extend(rows)
    return Split(
        sorted(train, key=lambda row: row.at),
        sorted(test, key=lambda row: row.at),
    )


def choose_strategy(labelled_count: int) -> str:
    return "ZeroShot" if labelled_count < MIN_LABELLED_FOR_SUPERVISED else "validation"


def _new_classifier(
    strategy: str, embedder: Embedder, class_weight: str | None = "balanced"
) -> SupervisedClassifier:
    if strategy == "EmbedLR":
        return EmbedLR(embedder, class_weight=class_weight)
    if strategy == "TfidfLR":
        return TfidfLR(class_weight=class_weight)
    raise ValueError(f"Unknown routing classifier: {strategy}")


def _metrics(
    classifier: SupervisedClassifier | ZeroShot,
    examples: list[RoutingExample],
    profiles: list[DepartmentProfile] | None = None,
) -> dict[str, Any]:
    labels = sorted({row.label for row in examples})
    if isinstance(classifier, ZeroShot) and profiles:
        scores = classifier._batch_scores([row.text for row in examples], profiles)
        logits = (scores - scores.max(axis=1, keepdims=True)) / classifier.temperature
        probabilities = np.exp(logits)
        probabilities /= probabilities.sum(axis=1, keepdims=True)
        guessed = [profiles[index].label for index in np.argmax(probabilities, axis=1)]
        confidences = probabilities.max(axis=1).tolist()
    elif isinstance(classifier, TfidfLR):
        features = classifier.vectorizer.transform([row.text for row in examples])
        probabilities = classifier.model.predict_proba(features)
        probabilities = _calibrated_probabilities(probabilities, classifier.temperature)
        guessed = [
            str(classifier.model.classes_[index])
            for index in np.argmax(probabilities, axis=1)
        ]
        confidences = probabilities.max(axis=1).tolist()
    elif isinstance(classifier, EmbedLR):
        features = classifier._embedder().embed([row.text for row in examples])
        probabilities = classifier.model.predict_proba(features)
        probabilities = _calibrated_probabilities(probabilities, classifier.temperature)
        guessed = [
            str(classifier.model.classes_[index])
            for index in np.argmax(probabilities, axis=1)
        ]
        confidences = probabilities.max(axis=1).tolist()
    else:
        predicted = [classifier.classify(row.text, profiles) for row in examples]
        guessed = [value.label if value else "" for value in predicted]
        confidences = [value.confidence if value else 0.0 for value in predicted]
    calibration_bins = []
    calibration_error = 0.0
    for lower in np.arange(0.0, 1.0, 0.1):
        indexes = [
            index
            for index, confidence in enumerate(confidences)
            if lower <= confidence < lower + 0.1 or (lower >= 0.9 and confidence == 1.0)
        ]
        if not indexes:
            continue
        average_confidence = float(np.mean([confidences[index] for index in indexes]))
        accuracy = float(
            np.mean([guessed[index] == examples[index].label for index in indexes])
        )
        calibration_error += (
            len(indexes) / len(examples) * abs(average_confidence - accuracy)
        )
        calibration_bins.append(
            {
                "range": f"{lower:.1f}-{lower + 0.1:.1f}",
                "count": len(indexes),
                "confidence": average_confidence,
                "accuracy": accuracy,
            }
        )
    return {
        "macro_f1": float(
            f1_score(
                [row.label for row in examples],
                guessed,
                average="macro",
                labels=labels,
                zero_division=0,
            )
        ),
        "accuracy": float(accuracy_score([row.label for row in examples], guessed)),
        "per_class_recall": {
            label: float(value)
            for label, value in zip(
                labels,
                recall_score(
                    [row.label for row in examples],
                    guessed,
                    labels=labels,
                    average=None,
                    zero_division=0,
                ),
                strict=True,
            )
        },
        "confusion_matrix": confusion_matrix(
            [row.label for row in examples], guessed, labels=labels
        ).tolist(),
        "labels": labels,
        "expected_calibration_error": calibration_error,
        "calibration_bins": calibration_bins,
    }


def _calibrated_probabilities(
    probabilities: np.ndarray, temperature: float
) -> np.ndarray:
    logits = np.log(np.clip(probabilities, 1e-8, 1.0)) / temperature
    logits -= logits.max(axis=1, keepdims=True)
    calibrated = np.exp(logits)
    return calibrated / calibrated.sum(axis=1, keepdims=True)


def train_best(
    examples: list[RoutingExample],
    embedder: Embedder,
    profiles: list[DepartmentProfile] | None = None,
    *,
    zero_shot_floor: bool = True,
) -> tuple[SupervisedClassifier | None, dict[str, Any]]:
    """Fit EmbedLR/TfidfLR and select on a time-held validation set by macro F1."""
    examples = dedupe_embeddings(examples, embedder)
    validation = split_by_time(examples, 0.15)
    if not validation.test or len({row.label for row in validation.train}) < 2:
        return None, {
            "strategy": "ZeroShot" if zero_shot_floor else "IssueDefault",
            "labelled_count": len(examples),
        }
    reports: dict[str, Any] = {}
    zero_metrics: dict[str, Any] | None = None
    if zero_shot_floor and profiles:
        zero_shot = ZeroShot(embedder)
        zero_shot.calibrate(
            [row.text for row in validation.test],
            [row.label for row in validation.test],
            profiles,
        )
        zero_metrics = _metrics(zero_shot, validation.test, profiles)
        zero_metrics["temperature"] = zero_shot.temperature
        reports["ZeroShot"] = zero_metrics
    if choose_strategy(len(examples)) == "ZeroShot":
        if zero_metrics:
            reports.update(zero_metrics)
        reports.update(
            strategy="ZeroShot" if zero_shot_floor else "IssueDefault",
            labelled_count=len(examples),
        )
        return None, reports
    trained: dict[str, SupervisedClassifier] = {}
    for strategy in ("EmbedLR", "TfidfLR"):
        model = _new_classifier(strategy, embedder)
        model.fit(
            [row.text for row in validation.train],
            [row.label for row in validation.train],
        )
        model.calibrate(
            [row.text for row in validation.test],
            [row.label for row in validation.test],
        )
        reports[strategy] = _metrics(model, validation.test)
        reports[strategy]["temperature"] = model.temperature
        trained[strategy] = model
    selected = max(trained, key=lambda name: reports[name]["macro_f1"])
    if zero_metrics and zero_metrics["macro_f1"] >= reports[selected]["macro_f1"]:
        reports.update(zero_metrics)
        reports.update(
            strategy="ZeroShot",
            labelled_count=len(examples),
            validation_cutoff=max(row.at for row in validation.train).isoformat(),
        )
        return None, reports
    final = _new_classifier(selected, embedder)
    final.fit([row.text for row in examples], [row.label for row in examples])
    # Reuse held-out temperature from validation after fitting the complete dataset.
    final.temperature = trained[selected].temperature
    reports.update(reports[selected])
    reports.update(
        strategy=selected,
        labelled_count=len(examples),
        validation_cutoff=max(row.at for row in validation.train).isoformat(),
    )
    return final, reports


def embedding_fingerprint(vector: np.ndarray) -> str:
    """Stable digest useful in fixture assertions and snapshot metadata."""
    return hashlib.sha256(np.round(vector, 1).tobytes()).hexdigest()
