# 0013 — Calibrated routing confidence threshold

**Status:** Accepted for M9

Calibrate classifier probabilities on held-out validation examples with temperature
scaling. A tenant can change the confidence threshold from the Routing settings page;
the default is 0.60. Predictions below the threshold route to Triage and keep the
model's label, confidence and explanation for auditing. Inference errors and timeouts
fall back to the existing RuleRouter.

The threshold applies to department selection. Priority remains a separately trained,
calibrated task and otherwise comes from the selected issue or the P3 default.
