# apuris_ml

Apuris's machine-learning package, used by the backend API and worker. No database or
web code lives here: the backend loads data, calls these functions and stores results.

| Module | What it does |
| --- | --- |
| `apuris_ml.text` | `redact()` (emails, phones, URLs, card numbers, order IDs) and `clean_ticket()` (strips quoted replies, signatures, greetings) |
| `apuris_ml.embed` | `Embedder` protocol; `paraphrase-multilingual-MiniLM-L12-v2` (384-d, Hindi/Hinglish aware) and a deterministic `HashingEmbedder` for tests |
| `apuris_ml.cluster` | HDBSCAN leaves → noise attachment → Ward-linkage groups and categories (depth 3) |
| `apuris_ml.naming` | c-TF-IDF keywords, extractive customer-voice titles, slugs |
| `apuris_ml.llm` | `LLMClient` protocol: `HeuristicLLM` (default, no model), `AnthropicLLM`, `OpenAICompatibleLLM` |
| `apuris_ml.pipeline` | `generate_tree()`: tickets in, draft category › group › issue tree out |
| `apuris_ml.routing.zeroshot` | Shared classifier interface and zero-shot routing over department profiles |
| `apuris_ml.routing.classifiers` | Calibrated multilingual EmbedLR and word/character TfidfLR |
| `apuris_ml.routing.training` | Embedding dedupe, time-stratified splits, strategy selection and evaluation metrics |

See [ADR 0009](../docs/decisions/0009-issue-tree-clustering-and-optional-llm.md) for the
design and `eval_tree.py` for the offline evaluation.

Routing training and serving notes are in [ADR 0012](../docs/decisions/0012-classifier-strategy-by-data-size.md),
[ADR 0013](../docs/decisions/0013-calibrated-confidence-threshold.md) and
[the Stage C routing evaluation](../docs/eval/stage-c-routing.md). The backend CLI is
`python -m apuris_ml.routing.train --tenant <slug>`; serialized estimators are uploaded
to MinIO and never stored in this repository. `ml-service` runs the independent
FastAPI application in `backend/app/ml_service.py`.

## LLM (optional)

Off by default. Set `APURIS_LLM_PROVIDER=anthropic` (uses `ANTHROPIC_API_KEY` or
`APURIS_LLM_API_KEY`; model `APURIS_LLM_MODEL`, default `claude-opus-5-5`) or
`APURIS_LLM_PROVIDER=openai` with `APURIS_LLM_BASE_URL` and `APURIS_LLM_MODEL` for any
OpenAI-compatible server. Only redacted text from one cluster is sent per call.

## Tests

```sh
cd backend && uv run pytest ../ml/tests   # uses the hashing embedder; no model download
```

The sentence-transformers model (~470 MB) is downloaded on first use into the Hugging
Face cache (a docker volume in compose). Model weights are never committed.
