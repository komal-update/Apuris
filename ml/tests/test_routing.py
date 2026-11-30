import io
from datetime import UTC, datetime, timedelta

import joblib

from apuris_ml.embed import HashingEmbedder
from apuris_ml.routing.classifiers import EmbedLR, TfidfLR
from apuris_ml.routing.training import (
    RoutingExample,
    _metrics,
    choose_strategy,
    dedupe_embeddings,
    split_by_time,
    train_best,
)
from apuris_ml.routing.zeroshot import DepartmentProfile


def test_cold_start_strategy_threshold():
    assert choose_strategy(0) == "ZeroShot"
    assert choose_strategy(499) == "ZeroShot"
    assert choose_strategy(500) == "validation"


def test_time_split_is_stratified_and_keeps_newest_rows_out():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        RoutingExample(
            f"issue {label} {index}", label, start + timedelta(days=index), example_id=str(index)
        )
        for label in ("billing", "playback")
        for index in range(10)
    ]
    split = split_by_time(rows)
    assert {row.label for row in split.test} == {"billing", "playback"}
    assert all(
        row.at > max(r.at for r in split.train if r.label == row.label) for row in split.test
    )


def test_duplicate_embeddings_do_not_cross_split():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        RoutingExample("app crashes at launch", "app", start, example_id="old"),
        RoutingExample("app crashes at launch", "app", start + timedelta(days=1), example_id="new"),
        RoutingExample("refund my payment", "billing", start + timedelta(days=2), example_id="b1"),
    ]
    unique = dedupe_embeddings(rows, HashingEmbedder())
    assert [row.example_id for row in unique].count("new") == 1
    assert "old" not in [row.example_id for row in unique]


def test_tfidf_lr_explains_and_calibrates_predictions():
    texts = [
        "refund failed payment card",
        "charge duplicate payment invoice",
        "music playback stops song",
        "audio stream buffering music",
    ] * 3
    labels = ["billing", "billing", "playback", "playback"] * 3
    model = TfidfLR()
    model.fit(texts, labels)
    temperature = model.calibrate(texts, labels)
    result = model.classify("payment charge duplicate")
    assert temperature > 0
    assert result is not None
    assert result.label == "billing"
    assert 0 <= result.confidence <= 1
    assert result.terms


def test_validation_metrics_include_calibration_bins():
    rows = [
        RoutingExample("duplicate billing payment", "billing", datetime(2026, 1, 1, tzinfo=UTC)),
        RoutingExample("music playback buffer", "playback", datetime(2026, 1, 2, tzinfo=UTC)),
    ]
    model = TfidfLR()
    model.fit([row.text for row in rows], [row.label for row in rows])
    result = _metrics(model, rows)
    assert 0 <= result["expected_calibration_error"] <= 1
    assert result["calibration_bins"]


def test_train_best_calibrates_zero_shot_and_supervised_candidates():
    start = datetime(2025, 1, 1, tzinfo=UTC)
    rows = [
        RoutingExample(
            f"{label} issue payment sound example {index}",
            label,
            start + timedelta(days=index),
            example_id=str(index),
        )
        for label in ("billing", "playback")
        for index in range(250)
    ]
    profiles = [
        DepartmentProfile("billing", "billing payment invoices and subscription charges"),
        DepartmentProfile("playback", "music playback audio stream and buffering"),
    ]
    model, metrics = train_best(rows, HashingEmbedder(), profiles)
    assert metrics["strategy"] in {"ZeroShot", "EmbedLR", "TfidfLR"}
    assert "temperature" in metrics
    assert model is None if metrics["strategy"] == "ZeroShot" else model is not None
    assert metrics["macro_f1"] >= 0


def test_embed_lr_artifact_does_not_bundle_embedding_model_state():
    texts = ["billing refund payment", "playback music audio"] * 3
    labels = ["billing", "playback"] * 3
    model = EmbedLR(HashingEmbedder())
    model.fit(texts, labels)
    artifact = io.BytesIO()
    joblib.dump(model, artifact)
    artifact.seek(0)
    restored = joblib.load(artifact)
    assert restored.embedder is None
    restored.embedder = HashingEmbedder()
    assert restored.classify("refund payment") is not None
