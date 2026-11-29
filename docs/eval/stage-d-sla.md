# Stage D SLA risk evaluation

## Status

Evaluation metrics are pending the Tunewave/ Brightcart fictional replay corpus. No model
target is claimed from the built-in baseline alone. The scoring endpoint currently uses
the text-free logistic fallback; the model training helper compares calibrated logistic
regression and histogram gradient boosting on a chronological 85/15 split once labelled
snapshots are available.

## Required report

Replay tickets in timestamp order. Use the newest 15% for holdout evaluation and keep all
snapshots for a ticket within their chronological position. Report:

| Metric | Result |
| --- | --- |
| AUC | Pending seeded replay |
| Precision at configured High threshold | Pending seeded replay |
| Recall at configured High threshold | Pending seeded replay |
| Breaches flagged High at least 60 minutes ahead (G5) | Pending seeded replay |
| Median warning lead time | Pending seeded replay |
| Baseline: time used ≥ 75% | Pending seeded replay |
| Target: AUC ≥ 0.80 | Not evaluated |
| Target: ≥ 70% of breaches warned High at least 60 minutes early | Not evaluated |

## Leakage controls

Snapshots contain only values available at their `slot_at`; labels remain NULL until a
timer stops or breaches. Risk features exclude comment text. The holdout is split by
ticket time rather than random row sampling. Reopened resolution timers use a new cycle.
