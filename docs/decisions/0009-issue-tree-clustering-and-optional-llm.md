# 0009: Issue-tree clustering approach and LLM-optional design

**Status:** Accepted, 2026-11-28

## Context
M4 turns a tenant's ticket history into a three-level help-centre tree (category ›
group › issue) that an admin edits and publishes. It must work for 18k tickets in under
five minutes on a laptop CPU, handle Hindi and Hinglish, cover at least 85% of tickets,
and work with no LLM at all. Tenants with little history still need a tree.

## Decision
1. **Embeddings.** `paraphrase-multilingual-MiniLM-L12-v2` (384-d, sentence-transformers,
   CPU), on subject + body after `apuris_ml.text.clean_ticket()`, which strips quoted
   replies, signatures and greetings and runs `redact()` (emails, phones, URLs, card
   numbers, order IDs). Identical texts are embedded once. Vectors are stored in
   `historical_ticket.embedding` (pgvector) and reused on the next run.
2. **Leaves: UMAP + HDBSCAN.** UMAP (cosine, 10-d) on distinct vectors, then scikit-learn
   HDBSCAN (`leaf` selection, `min_cluster_size = max(15, n/400)`). If it finds fewer
   than 10 leaves, it is re-run with smaller clusters. If it finds more than 40, the
   closest leaves are merged (average linkage on centroids).
3. **Noise attachment.** HDBSCAN typically leaves 10-30% of tickets as noise, which
   would make 85% coverage unreachable. A noise point joins its most similar leaf when
   the cosine similarity to the leaf centroid is ≥ 0.6. Below that it stays unassigned.
   Both numbers are reported (`raw_noise_pct`, `noise_pct`); coverage counts only
   assigned tickets over all historical tickets.
4. **Groups and categories: Ward linkage on leaf centroids.** We tried average and
   complete linkage too. On Tunewave, average linkage put 14 of 40 leaves into one
   category, while Ward gave balanced, department-shaped categories. The category count
   (4-8) is chosen by silhouette; each category gets 2-4 groups (1 if it has ≤ 2 leaves).
5. **Naming without an LLM.** c-TF-IDF keywords per node. An issue's default title is the
   customer's own subject line that covers the most keyword weight ("Double charge this
   month"); its description is the first sentence of the most central ticket. A category
   takes the department most of its tickets went to (≥ 60%), otherwise its top keywords.
   Titles are unique within a tree.
6. **LLM optional.** `apuris_ml.llm.LLMClient` has two calls: `name_node` and
   `draft_steps`. `HeuristicLLM` (the default) returns nothing, so callers keep the
   heuristic output, and fix steps get the placeholder "Our team will help with this."
   `APURIS_LLM_PROVIDER=anthropic` (official SDK, `claude-opus-5-5` by default, low effort,
   server-side refusal fallback) or `openai` (any OpenAI-compatible endpoint) turns it
   on. The model only sees redacted samples from one cluster per call. Any error or
   refusal falls back to the heuristic. Every generated step is marked `needs_review`,
   and publishing requires at least one reviewed step per active issue.
7. **Small tenants.** Fewer than 300 tickets: the job copies the starter tree for the
   tenant's onboarding template or industry (`app/seed/trees/`, SaaS as fallback) as a
   draft with source `template`.
8. **Versions keep their own assignments** (`issue_node_ticket`). Merges, splits and
   restores move rows there. `historical_ticket.issue_node_id` mirrors only the
   *published* version, as the label later stages (M9 classifier, M13) train on.
9. **The job** (`app.jobs.issue_tree.generate_issue_tree`) is idempotent: one active job
   per tenant (partial unique index), embeddings committed in batches, and the tree
   written in one transaction that first deletes anything an earlier attempt of the
   same job wrote. Progress (stage + %) goes to `job_run` for the console's progress bar.

## Consequences
- Tunewave's 17,593 tickets: 40 leaves, 99.85% coverage, 91% mean department purity
  over active leaves, 38 s end to end (`docs/eval/stage-b-tree.md`).
- Tests use a deterministic hashing embedder (`EMBEDDING_MODEL=hashing`), so CI never
  downloads the model. The real model (~470 MB) is cached in a docker volume.
- torch (CPU wheels only) is a backend dependency, because the API embeds KB articles
  on save and, from M5, search queries. That adds about 1 GB to the image and ~500 MB of
  RAM once the model loads.
- Noise attachment trades some purity for coverage. The threshold is a parameter
  (`ClusterParams.noise_similarity`) and the eval script shows its effect.
- Vague tickets can still form small clusters ("Question", "Urgent"). They're kept so
  admins see them, and are easy to deactivate.
