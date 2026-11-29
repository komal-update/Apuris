"""Reproducible offline routing experiments for the fictional Tunewave seed data.

Run from the repository root with `PYTHONPATH=ml python ml/eval_routing.py`.
An optional chat CSV may be supplied with `--chat-csv`; it must contain
`subject`, `body`, `department`, `created`, and `issue_path` columns.
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relay_ml.embed import get_embedder
from relay_ml.routing.classifiers import EmbedLR, TfidfLR
from relay_ml.routing.training import (
    RoutingExample,
    _metrics,
    dedupe_embeddings,
    split_by_time,
)
from relay_ml.routing.zeroshot import DepartmentProfile, ZeroShot

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "infra/seed/tunewave_tickets.csv"
TEMPLATE_PATH = ROOT / "backend/app/seed/templates/music_streaming.json"
TREE_PATH = ROOT / "backend/app/seed/trees/music_streaming.json"
REPORT_PATH = ROOT / "docs/eval/stage-c-routing.md"
ALIASES = {
    "billing": "Billing",
    "billing & payments": "Billing",
    "payments": "Billing",
    "accounts": "Accounts & Security",
    "account security": "Accounts & Security",
    "accounts & security": "Accounts & Security",
    "playback": "Playback Engineering",
    "playback eng": "Playback Engineering",
    "playback engineering": "Playback Engineering",
    "mobile": "Mobile & Devices",
    "devices": "Mobile & Devices",
    "mobile & devices": "Mobile & Devices",
    "content": "Content & Licensing",
    "licensing": "Content & Licensing",
    "content & licensing": "Content & Licensing",
    "t&s": "Trust & Safety",
    "trust and safety": "Trust & Safety",
    "trust & safety": "Trust & Safety",
}


def _date(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    except ValueError:
        return None


def load_data(embedder: Any) -> tuple[list[RoutingExample], list[DepartmentProfile]]:
    with CSV_PATH.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    examples: list[RoutingExample] = []
    for row in rows:
        created = _date(row["Created"])
        label = ALIASES.get(row["Team"].strip().lower())
        if (
            not label
            or not created
            or not row["Subject"].strip()
            or not row["Description"].strip()
        ):
            continue
        examples.append(
            RoutingExample(
                text=f"{row['Subject']}\n{row['Description']}",
                label=label,
                at=created,
                priority=row["Priority"],
                example_id=row["Ticket ID"],
            )
        )
    template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    tree = json.loads(TREE_PATH.read_text(encoding="utf-8"))
    issue_titles: dict[str, list[str]] = {}
    for category in tree["categories"]:
        for group in category.get("groups", []):
            for issue in group.get("issues", []):
                issue_titles.setdefault(issue["department"], []).append(issue["title"])
    profiles = [
        DepartmentProfile(
            item["name"],
            " ".join(
                [
                    item["description"],
                    *item.get("aliases", []),
                    *issue_titles.get(item["name"], []),
                ]
            ),
        )
        for item in template["departments"]
    ]
    return dedupe_embeddings(examples, embedder), profiles


def _fit(
    strategy: str,
    texts: list[str],
    labels: list[str],
    embedder: Any,
    weight: str | None,
):
    model = (
        EmbedLR(embedder, class_weight=weight)
        if strategy == "EmbedLR"
        else TfidfLR(class_weight=weight)
    )
    model.fit(texts, labels)
    return model


def _latency_p95_ms(
    classifier: Any,
    examples: list[RoutingExample],
    profiles: list[DepartmentProfile] | None = None,
) -> float:
    sample = examples[: min(200, len(examples))]
    durations = []
    for row in sample:
        start = time.perf_counter()
        classifier.classify(row.text, profiles)
        durations.append((time.perf_counter() - start) * 1000)
    durations.sort()
    return (
        durations[min(len(durations) - 1, int(len(durations) * 0.95))]
        if durations
        else 0.0
    )


def _table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(str(value) for value in row) + " |" for row in rows)
    return "\n".join(lines)


def _svg_chart(data: dict[str, dict[str, float]]) -> str:
    width, height = 720, 330
    left, top, plot_w, plot_h = 70, 25, 610, 245
    colors = {"ZeroShot": "#6c5ce7", "EmbedLR": "#0984e3", "TfidfLR": "#00a884"}
    names = list(data)
    sizes = sorted({int(size) for values in data.values() for size in values})
    elements = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#fff"/>',
    ]
    for value in (0, 0.25, 0.5, 0.75, 1):
        y = top + plot_h * (1 - value)
        elements.append(f'<path d="M{left} {y:.1f}H{left+plot_w}" stroke="#ddd"/>')
        elements.append(
            f'<text x="{left-10}" y="{y+4:.1f}" text-anchor="end" font-size="12">{value:.2f}</text>'
        )
    max_size = max(sizes) if sizes else 1
    for model in names:
        points = []
        for size in sizes:
            score = data[model].get(str(size))
            if score is not None:
                x = left + plot_w * size / max_size
                y = top + plot_h * (1 - score)
                points.append(f"{x:.1f},{y:.1f}")
        elements.append(
            f'<polyline points="{" ".join(points)}" fill="none" stroke="{colors[model]}" stroke-width="3"/>'
        )
        for point in points:
            cx, cy = point.split(",")
            elements.append(
                f'<circle cx="{cx}" cy="{cy}" r="4" fill="{colors[model]}"/>'
            )
    elements.append(
        f'<text x="{left+plot_w/2}" y="{height-12}" text-anchor="middle" font-size="13">Labelled tickets (training subset)</text>'
    )
    for index, model in enumerate(names):
        x = left + index * 145
        elements.append(
            f'<rect x="{x}" y="{height-30}" width="14" height="4" fill="{colors[model]}"/><text x="{x+20}" y="{height-25}" font-size="12">{model}</text>'
        )
    elements.append("</svg>")
    return "\n".join(elements)


def run(chat_csv: Path | None = None) -> None:
    embedder = get_embedder()
    examples, profiles = load_data(embedder)
    split = split_by_time(examples)
    core = split_by_time(split.train, 0.15)
    validation, test = core.test, split.test
    reports: dict[str, dict[str, Any]] = {}
    models: dict[str, Any] = {}
    zero = ZeroShot(embedder)
    zero.calibrate(
        [row.text for row in validation], [row.label for row in validation], profiles
    )
    reports["ZeroShot"] = _metrics(zero, test, profiles)
    reports["ZeroShot"]["temperature"] = zero.temperature
    models["ZeroShot"] = zero
    for name in ("EmbedLR", "TfidfLR"):
        model = _fit(
            name,
            [row.text for row in core.train],
            [row.label for row in core.train],
            embedder,
            "balanced",
        )
        model.calibrate(
            [row.text for row in validation], [row.label for row in validation]
        )
        reports[name] = _metrics(model, test)
        reports[name]["temperature"] = model.temperature
        models[name] = model

    curve: dict[str, dict[str, float]] = {name: {} for name in models}
    requested_sizes = [50, 100, 250, 500, 1000, 2000, 5000, len(core.train)]
    chronology = sorted(core.train, key=lambda row: (row.at, row.example_id or ""))
    for requested in requested_sizes:
        subset = chronology[: min(requested, len(chronology))]
        if not subset:
            continue
        for name in models:
            if name == "ZeroShot":
                candidate = ZeroShot(embedder)
                candidate.temperature = zero.temperature
                score = _metrics(candidate, test, profiles)["macro_f1"]
            elif len({row.label for row in subset}) > 1:
                candidate = _fit(
                    name,
                    [row.text for row in subset],
                    [row.label for row in subset],
                    embedder,
                    "balanced",
                )
                candidate.temperature = models[name].temperature
                score = _metrics(candidate, test)["macro_f1"]
            else:
                score = 0.0
            curve[name][str(requested)] = score

    smallest = sorted(
        Counter(row.label for row in core.train).items(), key=lambda item: item[1]
    )[:2]
    imbalance_rows: list[list[object]] = []
    for name in ("EmbedLR", "TfidfLR"):
        for weight in (None, "balanced"):
            model = _fit(
                name,
                [row.text for row in core.train],
                [row.label for row in core.train],
                embedder,
                weight,
            )
            values = _metrics(model, test)
            for label, _ in smallest:
                imbalance_rows.append(
                    [
                        name,
                        weight or "unbalanced",
                        label,
                        f"{values['per_class_recall'][label]:.3f}",
                    ]
                )

    guided = "No chat-created ticket export was present in the seed dataset, so guided-flow ablation could not be measured. The evaluator accepts `--chat-csv` with `subject, body, department, created, issue_path` columns; that input is needed to compare the same held-out chat tickets with and without `issue_path`."
    if chat_csv:
        guided = _evaluate_guided(chat_csv, embedder)

    main_rows = [
        [
            name,
            f"{values['macro_f1']:.3f}",
            f"{values['accuracy']:.3f}",
            f"{values['temperature']:.3f}",
            f"{_latency_p95_ms(models[name], test, profiles if name == 'ZeroShot' else None):.3f}",
        ]
        for name, values in reports.items()
    ]
    class_rows = [
        [name, label, f"{value:.3f}"]
        for name, values in reports.items()
        for label, value in values["per_class_recall"].items()
    ]
    calibration_rows = [
        [
            name,
            values["expected_calibration_error"],
            item["range"],
            item["count"],
            f"{item['confidence']:.3f}",
            f"{item['accuracy']:.3f}",
        ]
        for name, values in reports.items()
        for item in values["calibration_bins"]
    ]
    sizes = sorted(curve["ZeroShot"], key=int)
    curve_rows = [
        [size, *(f"{curve[name][size]:.3f}" for name in models)] for size in sizes
    ]
    report = f"""# Stage C routing evaluation

Generated from the fictional Tunewave history (`{len(examples):,}` usable, deduplicated examples) on {datetime.now(UTC).date().isoformat()}. All splits are temporal; the newest 15% per department is the final test set and duplicates are removed before splitting using quantized embedding fingerprints. Embeddings: `{embedder.name}`. Validation data is taken from the training period to calibrate confidence temperatures. CPU, single-process run.

## Main held-out results

 {_table(['Strategy', 'Macro F1', 'Accuracy', 'Temperature', 'P95 CPU classify ms'], main_rows)}

### Per-class recall

{_table(['Strategy', 'Department', 'Recall'], class_rows)}

{_svg_chart(curve)}

The model selected for a tenant with at least 500 labelled examples is the validation winner among EmbedLR and TfidfLR, unless ZeroShot has an equal or better validation macro F1. The chart measures final held-out macro F1 for the requested training sizes; sizes larger than the available training pool are capped at the full pool.

## Cold-start learning curve

{_table(['Training rows', *models], curve_rows)}

## Guided-flow value (G6)

{guided}

## Class imbalance (G4)

Smallest departments in this historical split: {', '.join(label for label, _ in smallest)}.

{_table(['Model', 'Class weight', 'Department', 'Recall'], imbalance_rows)}

## Calibration, confusion matrix and latency

Confidence is temperature-scaled on the validation subset. Per-class recall above and confusion matrices below use the held-out test data. The following reliability bins compare mean confidence with observed accuracy; ECE is weighted by the number of examples in each bin. P95 CPU classification latency over up to 200 test examples is reported above; it excludes API/network overhead and cold model load.

{_table(['Strategy', 'ECE', 'Confidence bin', 'Count', 'Mean confidence', 'Accuracy'], calibration_rows)}

"""
    for name, values in reports.items():
        report += f"### {name} confusion matrix\n\nLabels: `{', '.join(values['labels'])}`\n\n```text\n{json.dumps(values['confusion_matrix'])}\n```\n\n"
    REPORT_PATH.write_text(report, encoding="utf-8")
    print(f"Wrote {REPORT_PATH.relative_to(ROOT)}")
    print(
        _table(["Strategy", "Macro F1", "Accuracy", "Temperature", "P95 ms"], main_rows)
    )


def _evaluate_guided(path: Path, embedder: Any) -> str:
    with path.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    needed = {"subject", "body", "department", "created", "issue_path"}
    if not rows or not needed.issubset(rows[0]):
        raise ValueError(
            f"chat export must include columns: {', '.join(sorted(needed))}"
        )
    examples_with, examples_without = [], []
    for index, row in enumerate(rows):
        date = datetime.fromisoformat(row["created"].replace("Z", "+00:00"))
        text = f"{row['subject']}\n{row['body']}"
        examples_without.append(
            RoutingExample(text, row["department"], date, example_id=str(index))
        )
        examples_with.append(
            RoutingExample(
                f"{row['issue_path']}\n{text}",
                row["department"],
                date,
                example_id=str(index),
            )
        )
    results = []
    for label, collection in (
        ("Without issue path", examples_without),
        ("With issue path", examples_with),
    ):
        split = split_by_time(dedupe_embeddings(collection, embedder))
        if not split.test or len({row.label for row in split.train}) < 2:
            results.append(
                f"{label}: insufficient labelled examples for a stratified split"
            )
            continue
        model = TfidfLR()
        model.fit([row.text for row in split.train], [row.label for row in split.train])
        metrics = _metrics(model, split.test)
        results.append(
            f"{label}: macro F1 {metrics['macro_f1']:.3f} on {len(split.test)} held-out tickets"
        )
    return "\n".join(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat-csv", type=Path)
    run(parser.parse_args().chat_csv)
