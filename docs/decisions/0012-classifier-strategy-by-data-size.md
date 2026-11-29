# 0012 — Classifier strategy by tenant data size

**Status:** Accepted for M9

Use ZeroShot from department descriptions (and published issue titles) when a tenant
has fewer than 500 unique labelled examples. Above that threshold, fit EmbedLR and
TfidfLR and select by validation macro F1, with ZeroShot as the performance floor.
Priority uses the same supervised candidates and otherwise falls back to the issue
default or P3. Optional transformer fine-tuning is skipped when a GPU is unavailable.

The threshold makes onboarding work for tenants with no history while keeping the
supervised comparison meaningful for tenants with enough labels. Duplicates are
collapsed by normalized embedding before the per-class temporal split.
