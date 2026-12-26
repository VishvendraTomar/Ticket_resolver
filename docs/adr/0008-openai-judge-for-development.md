# ADR-0008: An OpenAI model as the reranker, for development only

- Status: Accepted (owner, 2026-12-24)
- Changes: PLAN §5 #4 (Cohere Rerank), for development. Builds on ADR-0004, ADR-0006.

## Decision
- `RERANKER_PROVIDER=openai` has a small OpenAI model (default `gpt-5.6-luna`) grade each
  candidate from 0 to 3. Called through LiteLLM. The owner already has a key; Cohere isn't needed yet.
- `RERANKER_PROVIDER=none` (default) keeps the search order and judges nothing.
- Vertex stays the provider for embeddings and tagging (ADR-0006).
- OpenAI is refused unless `ENVIRONMENT` is local or test: EU processing needs OpenAI's
  approval, which we don't have. Production needs Cohere or another EU-approved reranker.

## Consequences
- Grades have a meaning ("partly answers"), so "nothing covers this" works before calibration.
  A dedicated reranker's score would need a calibrated threshold.
- Slower than a dedicated reranker. Compare with Cohere in the M3 ablation.
