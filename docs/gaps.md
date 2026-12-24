# Gaps at the current stage (2026-11-28)

> **2026-12-23:** M3 has started. What's done and what's left of it is in
> [PROGRESS.md](PROGRESS.md); the M3 list in section 5 predates that.

**Where we are:** M1 is complete. M2 is built and CI is green on all three
jobs (since `8a7c1e5`). M3–M7 haven't started. This document lists
everything that's missing, unverified or undecided, so nothing is mistaken
for done.

It has five parts:
1. Blocking M2 sign-off.
2. Built, but never verified for real.
3. Decisions needed from the owner.
4. Known limits and deferred items in what's built.
5. Spec features not built yet, by milestone.

Each gap says where it's tracked and when it's planned.

---

## 1. Blocking M2 sign-off

| # | Gap | Why it matters | To close it |
|---|-----|----------------|-------------|
| 1.1 | ~~Live Vertex tests have never run~~ **Done 2026-12-24:** live tests and `demo_m2` pass on Vertex. HNSW is still unbuilt | Real embeddings, the HNSW index on real vectors, and real LLM tag suggestions are untested. Every M2 test used the fake embedder and fake LLM | Owner provides a Vertex project + ADC. Then run `RUN_LIVE=1 VERTEX_PROJECT=… uv run pytest tests/live -m live`, and `demo_m2.py` with `EMBEDDINGS_PROVIDER=vertex LLM_PROVIDER=vertex` (PROGRESS "M2 — what's left" #2) |
| 1.2 | **The quality of AI tag suggestions is unmeasured** | The fake LLM returns deterministic tags. Real suggestion accuracy is unknown until 1.1 runs | Record accuracy on the Northwind corpus during the live run |

Once these close, M2 is marked complete. M3 does not start without the
owner's go-ahead.

## 2. Built, but never verified for real

| # | Gap | Current evidence | Risk |
|---|-----|------------------|------|
| 2.1 | **Clerk sign-in has never run with real keys** | Verifier unit-tested with locally signed JWTs; web builds in Clerk mode with a dummy key | Claim mapping (email/name), `azp`, JWKS fetch in a real environment |
| 2.2 | **The devcontainer has never been built** | Each `post-create.sh` step was run by hand | The first new Codespace may fail setup |
| 2.3 | **Browser end-to-end tests aren't in the repo or CI** | One-off Playwright runs (M1: 12 steps; M2: 10 steps) | UI regressions go unnoticed. tenancy.md #25 relies on a manual run |
| 2.4 | **The scanned-PDF OCR test is skipped in CI** | Passes locally with `DOCLING_MODELS=1` | An OCR regression, such as the missing `onnxruntime` found earlier, wouldn't be caught in CI |
| 2.5 | **Token counts are estimates** (words × 1.3), not Gemini's tokenizer | Conservative by design | Chunk sizes (300–500) and `EMBED_MAX_TOKENS` are approximate. Check against real token counts in 1.1 |
| 2.6 | **Cloud SQL behaviour** | Tested only on Docker Postgres, where the owner is a superuser | **Found 2026-12-24: migration 0001 fails for an owner that isn't a superuser** (it sets `NOSUPERUSER` on `app_user`). Migration 0004 was tested with such an owner and works. On Cloud SQL the owner isn't a superuser. Re-check the SECURITY DEFINER lookup and the catalog test at deployment (ADR-0002) |

## 3. Decisions needed from the owner

| # | Decision | Needed by | Status |
|---|----------|-----------|--------|
| 3.1 | Vertex AI project + credentials, and whether **EU multi-region** processing is acceptable (`gemini-embedding-001` has no single-country processing; ADR-0006) | M2 sign-off | EU multi-region **accepted** 2026-12-10; project and ADC **connected** 2026-12-24 |
| 3.2 | **Reranker** provider (plan: Cohere Rerank, multilingual) | Start of M3 | **Decided** 2026-12-10: Cohere; API key still needed for live runs |
| 3.3 | **Review the Northwind corpus** (`seed/northwind/`). The M3 golden set (~60 cases, reviewed in batches of 25) is built on it | Start of M3 | Golden set on Northwind **approved** 2026-12-10; owner's review deferred (cases stay unreviewed until then) |
| 3.4 | **Strong LLM** for final answers | M4 | Open |
| 3.5 | Inbound **email provider** (EU residency) | M7a | Open |
| 3.6 | **GCP project and monthly budget** for deployment | When deployment is requested | Open |
| 3.7 | **Dependabot PRs.** Merge #1 (setup-uv) and #3 (web minor/patch); close #2 (superseded), #5 (`@types/node` 26) and #7 (Node 25); review the backend minor/patch group; #4 (TypeScript 7) fails `web` and #6 (ESLint 10) needs review | Now | Waiting on GitHub access or the owner |

## 4. Known limits and deferred items in what's built

### Tenancy and identity
| Gap | Planned | Tracked in |
|-----|---------|------------|
| Deleting a user in Clerk doesn't remove their memberships here; they just can't sign in. Needs a signature-verified webhook | M7b, before public sign-up | PROGRESS open items; tenancy.md "Not covered yet" |
| No invitations: add-member needs the person to have signed in once (404 otherwise) | M6 | PROGRESS |
| GDPR deletion of a workspace or requester vs the append-only audit trigger | M6 | tenancy.md; PLAN §4.15 |
| Membership is enforced at the app layer, in one dependency; RLS only scopes to the *current* workspace | Accepted limit, covered by the cross-tenant suite | ADR-0002; tenancy.md #16 |

### Knowledge base
| Gap | Planned | Tracked in |
|-----|---------|------------|
| **Switching embedding model isn't wired end to end.** `workspaces.active_embedding_model` and `activate_embedding_model()` exist, but there's no API route and no background re-embed task (the `maintenance` queue has no tasks yet). SPEC §7: "re-embed in the background; switch over only when complete" | Needed before any model change. Natural fit: M3, or the first time the model changes | New: not yet in PROGRESS |
| The contradiction check is deterministic only (same topic, overlapping chain and dates). The LLM check on candidate pairs comes later | M4 (PLAN §4.9) | ingestion.md "Not covered yet" |
| Precedence (`supersedes` / `supplements`, "replaces parent") is stored but not used | M3 retrieval (PLAN §4.5) | ingestion.md |
| No virus scanning of uploads | Before public sign-up (M7b) | ingestion.md |
| Layout-heavy PDFs (multi-column, footnotes): parse quality is judged by the parse report, not measured | M3 golden set | parsing.md |
| **No UI for workspace configuration**: topics, scope fields and the glossary are API-only | Settings screens (SPEC §20); not assigned to a milestone in PLAN | New |
| Embedding reuse is workspace-wide (same text + model), not per document | Deliberate; reversible | PROGRESS "M2 decisions" |

### Platform and operations
| Gap | Planned |
|-----|---------|
| No rate limiting at all (including uploads); no API keys | M6 (SPEC §18) |
| `SENTRY_DSN` not set anywhere; no metrics, dashboards or alerts (OpenTelemetry) | At deployment |
| No staging or production, no Terraform, no backups or restore runbook | Only when the owner asks for deployment (CLAUDE.md) |
| Connector credentials and KMS encryption: no connectors exist yet | M7b |

### Documentation drift
| Gap | Fix |
|-----|-----|
| The root `README.md` still says "M1 complete; M2–M4 not built", and its diagrams mark ingestion as planned | Update the status, roadmap table, diagrams and layout to M2 |
| `docs/PLAN.md` M1 names ADR-0001 as RLS; the actual numbering is shifted by one (0001 went to Neon) | Noted in PROGRESS; cosmetic |

## 5. Spec features not built yet (by milestone)

These are expected gaps: the next milestones. They're listed so it's clear
what the system **can't** do today. Above all, **it can't answer a ticket
yet.**

### M3 — Retrieval
- `requesters` with dated attribute history, `RequesterContext` with a source per value.
- Jurisdiction-chain builder, scope filter, work-location vs contracting-entity rule per topic.
- Query understanding: topic, intent, sub-questions, glossary rewrites, language, event date.
- SQL hard filter, then vector search (HNSW with iterative scan, or exact
  search for small sets) plus full-text search, then RRF fusion, then rerank
  from 50 down to 8.
- Parent expansion and one cross-reference hop, precedence labels, evidence score.
- Reranker provider (interface + fake + Cohere).
- Golden set v0 (~60 cases with wrong-country and outdated-version lures).
- Retrieval metrics and the **hard gate**: recall@8 ≥ 0.90, MRR ≥ 0.75,
  zero out-of-chain/scope/date chunks, on live providers.
- Ablation report: vector-only vs hybrid vs +rerank vs +rewriting.
- Failure-mode notes: context, retrieval, precedence.

### M4 — Resolution
- LangGraph flow with a typed `ResolutionState`. The node order is swapped so
  that `understand` runs before `resolve_context` (PLAN §4.3).
- Answer schema, generation, verifier checks 1–5, guardrails (Presidio PII
  masking configured per PLAN §4.15, injection screening, output checks).
- Handoff rules and escalation-reason enum, autonomy modes, confidence combiner.
- `tickets`, `ticket_messages`, `resolutions` tables, resolution trace, Langfuse tracing interface.
- `POST /v1/tickets/resolve` with SSE progress events, per-ticket cost cap.
- Test console UI.
- **Hard gate:** citation precision ≥ 0.95, faithfulness ≥ 0.90, no unverified claim in an answer.

### M5 — Evaluation
- Golden set grown to ~200 with every trap type. `eval_sets`, `eval_cases`, `eval_runs`, `eval_results`.
- Custom metrics plus DeepEval. RAGAS for synthetic test-set generation and as a secondary report.
- Verifier measured against human labels, plus a confidence calibration report.
- CI gate: an offline subset on every PR and a nightly live run. It fails on
  any drop of more than 3 points.
- Replay report from a CSV of historical tickets. Evaluation reports UI.

### M6 — Review and analytics
- Review inbox, `feedback`, API keys (hashed, scoped, revocable), rate limits.
- `usage_events`, cost tracking and budgets, analytics, production sampling.
- Invitations, GDPR deletion.

### M7a / M7b — Integration and launch
- M7a: HelpdeskConnector + Chatwoot, email intake, embeddable widget with
  signed requester identity, webhook dedupe.
- M7b: live-data tool framework + mock HR connector, public sign-up, Clerk
  deletion webhook, virus scanning.

### Not in any milestone until asked
- GCP deployment (Cloud Run, Cloud SQL, Memorystore, GCS, Secret Manager,
  KMS, Terraform), staging and production promotion, backups.
- Billing (PLAN §4.15: out of scope for V1 unless the owner says otherwise).
