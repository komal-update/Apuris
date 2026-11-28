# relay_ml

Relay's machine-learning package, used by the backend API and worker. No database or
web code lives here: the backend loads data, calls these functions and stores results.

| Module | What it does |
| --- | --- |
| `relay_ml.text` | `redact()` (emails, phones, URLs, card numbers, order IDs) and `clean_ticket()` (strips quoted replies, signatures, greetings) |
| `relay_ml.embed` | `Embedder` protocol; `paraphrase-multilingual-MiniLM-L12-v2` (384-d, Hindi/Hinglish aware) and a deterministic `HashingEmbedder` for tests |
| `relay_ml.cluster` | HDBSCAN leaves → noise attachment → Ward-linkage groups and categories (depth 3) |
| `relay_ml.naming` | c-TF-IDF keywords, extractive customer-voice titles, slugs |
| `relay_ml.llm` | `LLMClient` protocol: `HeuristicLLM` (default, no model), `AnthropicLLM`, `OpenAICompatibleLLM` |
| `relay_ml.pipeline` | `generate_tree()`: tickets in, draft category › group › issue tree out |

See [ADR 0009](../docs/decisions/0009-issue-tree-clustering-and-optional-llm.md) for the
design and `eval_tree.py` for the offline evaluation.

## LLM (optional)

Off by default. Set `RELAY_LLM_PROVIDER=anthropic` (uses `ANTHROPIC_API_KEY` or
`RELAY_LLM_API_KEY`; model `RELAY_LLM_MODEL`, default `claude-opus-5-5`) or
`RELAY_LLM_PROVIDER=openai` with `RELAY_LLM_BASE_URL` and `RELAY_LLM_MODEL` for any
OpenAI-compatible server. Only redacted text from one cluster is sent per call.

## Tests

```sh
cd backend && uv run pytest ../ml/tests   # uses the hashing embedder; no model download
```

The sentence-transformers model (~470 MB) is downloaded on first use into the Hugging
Face cache (a docker volume in compose). Model weights are never committed.
