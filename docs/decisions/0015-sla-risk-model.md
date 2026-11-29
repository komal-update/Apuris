# 0015: SLA risk model and bands

**Status:** Accepted

## Context

Agents need a probability and understandable warning drivers before an SLA deadline.
The platform also needs a startup path when an individual tenant has little history.

## Decision

Store text-free, time-bucketed snapshots with an eventual breach label. Use a calibrated
logistic regression as the explainable baseline and compare calibrated gradient boosting
on a chronological holdout. The shared fallback uses no text. Tenant-configured medium
and high thresholds map probabilities into Low, Medium and High bands. Persist scores and
the latest score reference on each timer.

## Consequences

Snapshots support later replay and model work without retaining ticket text in the risk
dataset. Risk drivers are shown as plain language. Thresholds are tenant settings. Model
quality claims must wait for the seeded replay and report AUC, high-band precision/recall,
G5 and warning lead time against the 75%-used rule.
