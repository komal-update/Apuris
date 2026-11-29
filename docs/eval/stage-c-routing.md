# Stage C routing evaluation

Generated from the fictional Tunewave history (`13,844` usable, deduplicated examples) on 2026-11-29. All splits are temporal; the newest 15% per department is the final test set and duplicates are removed before splitting using quantized embedding fingerprints. Embeddings: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`. Validation data is taken from the training period to calibrate confidence temperatures. CPU, single-process run.

## Main held-out results

 | Strategy | Macro F1 | Accuracy | Temperature | P95 CPU classify ms |
| --- | --- | --- | --- | --- |
| ZeroShot | 0.723 | 0.745 | 0.084 | 110.158 |
| EmbedLR | 0.895 | 0.902 | 0.884 | 48.048 |
| TfidfLR | 0.893 | 0.901 | 0.938 | 10.754 |

EmbedLR clears the 0.80 macro F1 target. The p95 figures measure CPU classifier calls only; the full `ml-service` HTTP and database path still needs a benchmark. A direct comparison with the Stage B RuleRouter needs held-out issue selections, which the historical CSV does not contain.

### Per-class recall

| Strategy | Department | Recall |
| --- | --- | --- |
| ZeroShot | Accounts & Security | 0.772 |
| ZeroShot | Billing | 0.843 |
| ZeroShot | Content & Licensing | 0.551 |
| ZeroShot | Mobile & Devices | 0.818 |
| ZeroShot | Playback Engineering | 0.841 |
| ZeroShot | Trust & Safety | 0.486 |
| EmbedLR | Accounts & Security | 0.924 |
| EmbedLR | Billing | 0.940 |
| EmbedLR | Content & Licensing | 0.858 |
| EmbedLR | Mobile & Devices | 0.903 |
| EmbedLR | Playback Engineering | 0.898 |
| EmbedLR | Trust & Safety | 0.854 |
| TfidfLR | Accounts & Security | 0.915 |
| TfidfLR | Billing | 0.940 |
| TfidfLR | Content & Licensing | 0.861 |
| TfidfLR | Mobile & Devices | 0.903 |
| TfidfLR | Playback Engineering | 0.901 |
| TfidfLR | Trust & Safety | 0.849 |

<svg xmlns="http://www.w3.org/2000/svg" width="720" height="330" viewBox="0 0 720 330">
<rect width="100%" height="100%" fill="#fff"/>
<path d="M70 270.0H680" stroke="#ddd"/>
<text x="60" y="274.0" text-anchor="end" font-size="12">0.00</text>
<path d="M70 208.8H680" stroke="#ddd"/>
<text x="60" y="212.8" text-anchor="end" font-size="12">0.25</text>
<path d="M70 147.5H680" stroke="#ddd"/>
<text x="60" y="151.5" text-anchor="end" font-size="12">0.50</text>
<path d="M70 86.2H680" stroke="#ddd"/>
<text x="60" y="90.2" text-anchor="end" font-size="12">0.75</text>
<path d="M70 25.0H680" stroke="#ddd"/>
<text x="60" y="29.0" text-anchor="end" font-size="12">1.00</text>
<polyline points="73.0,92.8 76.1,92.8 85.2,92.8 100.5,92.8 131.0,92.8 192.0,92.8 374.9,92.8 680.0,92.8" fill="none" stroke="#6c5ce7" stroke-width="3"/>
<circle cx="73.0" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="76.1" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="85.2" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="100.5" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="131.0" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="192.0" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="374.9" cy="92.8" r="4" fill="#6c5ce7"/>
<circle cx="680.0" cy="92.8" r="4" fill="#6c5ce7"/>
<polyline points="73.0,85.5 76.1,70.4 85.2,56.2 100.5,54.5 131.0,51.9 192.0,51.1 374.9,50.8 680.0,50.9" fill="none" stroke="#0984e3" stroke-width="3"/>
<circle cx="73.0" cy="85.5" r="4" fill="#0984e3"/>
<circle cx="76.1" cy="70.4" r="4" fill="#0984e3"/>
<circle cx="85.2" cy="56.2" r="4" fill="#0984e3"/>
<circle cx="100.5" cy="54.5" r="4" fill="#0984e3"/>
<circle cx="131.0" cy="51.9" r="4" fill="#0984e3"/>
<circle cx="192.0" cy="51.1" r="4" fill="#0984e3"/>
<circle cx="374.9" cy="50.8" r="4" fill="#0984e3"/>
<circle cx="680.0" cy="50.9" r="4" fill="#0984e3"/>
<polyline points="73.0,120.8 76.1,92.6 85.2,61.0 100.5,50.9 131.0,49.8 192.0,50.2 374.9,51.0 680.0,51.3" fill="none" stroke="#00a884" stroke-width="3"/>
<circle cx="73.0" cy="120.8" r="4" fill="#00a884"/>
<circle cx="76.1" cy="92.6" r="4" fill="#00a884"/>
<circle cx="85.2" cy="61.0" r="4" fill="#00a884"/>
<circle cx="100.5" cy="50.9" r="4" fill="#00a884"/>
<circle cx="131.0" cy="49.8" r="4" fill="#00a884"/>
<circle cx="192.0" cy="50.2" r="4" fill="#00a884"/>
<circle cx="374.9" cy="51.0" r="4" fill="#00a884"/>
<circle cx="680.0" cy="51.3" r="4" fill="#00a884"/>
<text x="375.0" y="318" text-anchor="middle" font-size="13">Labelled tickets (training subset)</text>
<rect x="70" y="300" width="14" height="4" fill="#6c5ce7"/><text x="90" y="305" font-size="12">ZeroShot</text>
<rect x="215" y="300" width="14" height="4" fill="#0984e3"/><text x="235" y="305" font-size="12">EmbedLR</text>
<rect x="360" y="300" width="14" height="4" fill="#00a884"/><text x="380" y="305" font-size="12">TfidfLR</text>
</svg>

The model selected for a tenant with at least 500 labelled examples is the validation winner among EmbedLR and TfidfLR, unless ZeroShot has an equal or better validation macro F1. The chart measures final held-out macro F1 for the requested training sizes; sizes larger than the available training pool are capped at the full pool.

## Cold-start learning curve

| Training rows | ZeroShot | EmbedLR | TfidfLR |
| --- | --- | --- | --- |
| 50 | 0.723 | 0.753 | 0.609 |
| 100 | 0.723 | 0.815 | 0.724 |
| 250 | 0.723 | 0.873 | 0.853 |
| 500 | 0.723 | 0.880 | 0.894 |
| 1000 | 0.723 | 0.890 | 0.899 |
| 2000 | 0.723 | 0.893 | 0.897 |
| 5000 | 0.723 | 0.895 | 0.894 |
| 10003 | 0.723 | 0.894 | 0.893 |

## Guided-flow value (G6)

Guided-flow ablation was not measured in this run: the local evaluation used the historical CSV only, and its Postgres seed database was unavailable. `make seed` now exports the 10 fictional, agent-confirmed chat tickets to `infra/seed/tunewave_chat_routing_eval.csv`. Re-run `python ml/eval_routing.py --chat-csv infra/seed/tunewave_chat_routing_eval.csv` after seeding to compare the same held-out chat tickets with and without `issue_path`.

## Class imbalance (G4)

Smallest departments in this historical split: Trust & Safety, Content & Licensing.

| Model | Class weight | Department | Recall |
| --- | --- | --- | --- |
| EmbedLR | unbalanced | Trust & Safety | 0.807 |
| EmbedLR | unbalanced | Content & Licensing | 0.858 |
| EmbedLR | balanced | Trust & Safety | 0.854 |
| EmbedLR | balanced | Content & Licensing | 0.858 |
| TfidfLR | unbalanced | Trust & Safety | 0.821 |
| TfidfLR | unbalanced | Content & Licensing | 0.861 |
| TfidfLR | balanced | Trust & Safety | 0.849 |
| TfidfLR | balanced | Content & Licensing | 0.861 |

## Calibration, confusion matrix and latency

Confidence is temperature-scaled on the validation subset. Per-class recall above and confusion matrices below use the held-out test data. The following reliability bins compare mean confidence with observed accuracy; ECE is weighted by the number of examples in each bin. P95 CPU classification latency over up to 200 test examples is reported above; it excludes API/network overhead and cold model load.

| Strategy | ECE | Confidence bin | Count | Mean confidence | Accuracy |
| --- | --- | --- | --- | --- | --- |
| ZeroShot | 0.033986974076900864 | 0.2-0.3 | 36 | 0.276 | 0.306 |
| ZeroShot | 0.033986974076900864 | 0.3-0.4 | 125 | 0.356 | 0.432 |
| ZeroShot | 0.033986974076900864 | 0.4-0.5 | 211 | 0.455 | 0.531 |
| ZeroShot | 0.033986974076900864 | 0.5-0.6 | 273 | 0.546 | 0.568 |
| ZeroShot | 0.033986974076900864 | 0.6-0.7 | 268 | 0.650 | 0.683 |
| ZeroShot | 0.033986974076900864 | 0.7-0.8 | 288 | 0.752 | 0.771 |
| ZeroShot | 0.033986974076900864 | 0.8-0.9 | 333 | 0.852 | 0.901 |
| ZeroShot | 0.033986974076900864 | 0.9-1.0 | 542 | 0.953 | 0.939 |
| EmbedLR | 0.04553807849111125 | 0.2-0.3 | 27 | 0.276 | 0.259 |
| EmbedLR | 0.04553807849111125 | 0.3-0.4 | 44 | 0.340 | 0.136 |
| EmbedLR | 0.04553807849111125 | 0.4-0.5 | 16 | 0.437 | 0.375 |
| EmbedLR | 0.04553807849111125 | 0.5-0.6 | 15 | 0.552 | 0.333 |
| EmbedLR | 0.04553807849111125 | 0.6-0.7 | 13 | 0.658 | 0.846 |
| EmbedLR | 0.04553807849111125 | 0.7-0.8 | 66 | 0.764 | 0.894 |
| EmbedLR | 0.04553807849111125 | 0.8-0.9 | 414 | 0.862 | 0.964 |
| EmbedLR | 0.04553807849111125 | 0.9-1.0 | 1481 | 0.950 | 0.931 |
| TfidfLR | 0.03480711079809191 | 0.2-0.3 | 41 | 0.269 | 0.220 |
| TfidfLR | 0.03480711079809191 | 0.3-0.4 | 39 | 0.337 | 0.103 |
| TfidfLR | 0.03480711079809191 | 0.4-0.5 | 17 | 0.444 | 0.235 |
| TfidfLR | 0.03480711079809191 | 0.5-0.6 | 3 | 0.541 | 0.000 |
| TfidfLR | 0.03480711079809191 | 0.7-0.8 | 28 | 0.768 | 0.964 |
| TfidfLR | 0.03480711079809191 | 0.8-0.9 | 351 | 0.869 | 0.952 |
| TfidfLR | 0.03480711079809191 | 0.9-1.0 | 1597 | 0.948 | 0.934 |

### ZeroShot confusion matrix

Labels: `Accounts & Security, Billing, Content & Licensing, Mobile & Devices, Playback Engineering, Trust & Safety`

```text
[[264, 14, 10, 42, 10, 2], [29, 393, 8, 29, 3, 4], [7, 13, 178, 19, 100, 6], [12, 11, 7, 311, 33, 6], [6, 9, 8, 28, 297, 5], [22, 8, 62, 11, 6, 103]]
```

### EmbedLR confusion matrix

Labels: `Accounts & Security, Billing, Content & Licensing, Mobile & Devices, Playback Engineering, Trust & Safety`

```text
[[316, 2, 5, 8, 6, 5], [5, 438, 7, 6, 2, 8], [10, 13, 277, 6, 7, 10], [7, 8, 6, 343, 3, 13], [7, 4, 6, 8, 317, 11], [9, 5, 5, 5, 7, 181]]
```

### TfidfLR confusion matrix

Labels: `Accounts & Security, Billing, Content & Licensing, Mobile & Devices, Playback Engineering, Trust & Safety`

```text
[[313, 0, 6, 5, 7, 11], [6, 438, 7, 5, 1, 9], [6, 13, 278, 5, 8, 13], [8, 8, 5, 343, 6, 10], [9, 4, 6, 6, 318, 10], [7, 5, 6, 5, 9, 180]]
```

