# Stage B: issue-tree evaluation (Tunewave)

Output of `ml/eval_tree.py` for the Tunewave seed tenant after `make seed`, which runs
the real generator on its imported history and publishes v1. Reproduce with:

```sh
make seed
docker compose run --rm backend python /ml/eval_tree.py --tenant tunewave --markdown
```

Settings: LLM off (`APURIS_LLM_PROVIDER=none`), default clustering parameters
(`min_cluster_size = max(15, n/400) = 43`, 10–40 leaves, 4–8 categories, noise
attachment at cosine ≥ 0.6), seed 42. Machine: 16-core laptop CPU, no GPU.

**Tunewave (tunewave), tree v1 (published, generated)**

| Metric | Value |
| --- | --- |
| Historical tickets | 17593 |
| Assigned to a leaf | 17566 |
| Coverage % | 99.85 |
| HDBSCAN noise % (before attachment) | 10.87 |
| Noise % (after attachment) | 0.15 |
| Noise points attached to a leaf | 1885 |
| Leaves | 40 |
| Active leaves | 35 |
| Categories | 8 |
| Groups | 15 |
| Leaf size: min | 58 |
| Leaf size: median | 408 |
| Leaf size: max | 937 |
| Mean department purity % (all leaves) | 82.72 |
| Mean department purity % (active leaves) | 91.42 |
| Ticket-weighted department purity % | 87.47 |
| Embedding model | sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 |
| LLM used | False |
| Generation time (s) | 37.15 |

## Reading the numbers

- **Coverage 99.85%** (target ≥ 85%). HDBSCAN alone leaves 10.9% of tickets as noise;
  1,885 of them are close enough (cosine ≥ 0.6) to a leaf centroid to be attached.
  The remaining 0.15% are vague or near-empty tickets.
- **40 leaves** (bounded 10–40). Five of them are clusters of vague tickets ("Question",
  "Urgent", "Feedback"...): the generator keeps them, with low department purity
  (~20%), so admins can see them. The seed deactivates them, which is what an admin
  would do in the editor, leaving **35 active issues**.
- **Department purity**: 91.4% mean over active leaves. The history has 6% of tickets
  deliberately filed under the wrong team, so ~94% is the ceiling for a perfect leaf.
  The 82.7% all-leaf mean includes the vague clusters.
- **Generation time 38.5 s** for 17,593 tickets (target < 5 min): cleaning 0.4 s,
  embedding about 20 s (3k distinct texts after de-duplication), UMAP + HDBSCAN about 15 s.
  An export with 18k all-distinct texts embeds in about 2 minutes on the same CPU.
