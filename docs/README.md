# Ticket Resolver documentation

Start here. This folder describes what has been built (M1 Foundation, M2
Knowledge base), how it works, how to run it, and what is still missing.

**Current stage (2026-12-11):** M1 is complete. M2 is built and CI is green;
its live run against Vertex AI is carried forward until credentials exist.
**M3 (retrieval) has the go-ahead** and is next, built in the Codespace
against fakes until Vertex and Cohere keys are added.

**Owner decisions taken before M3 (2026-12-10):**
- EU multi-region processing on Vertex AI is accepted (ADR-0006).
- Cohere Rerank is the reranker, behind an interface with a fake.
- The M3 golden set is built on the Northwind seed corpus; the owner's review
  of the corpus and cases comes later.

**Still open:** Vertex project + credentials, Cohere API key, the strong LLM
for final answers (M4). Full list in [gaps.md](gaps.md) §3.

## Read in this order

| Document | What it answers |
|----------|-----------------|
| [architecture.md](architecture.md) | How the system is put together: components, tenant isolation, the ingestion pipeline, data model, providers, jobs, web app |
| [api.md](api.md) | Every `/v1` endpoint, who may call it, and what it returns |
| [development.md](development.md) | Setting up, running, testing, CI, configuration |
| [RECOVERY.md](RECOVERY.md) | Step 1 of 5 built (documents): how a run continues after a failure, when a person takes over, how we find what went wrong, the live map |
| [gaps.md](gaps.md) | What isn't built, verified or decided yet, measured against SPEC and PLAN |

## Source documents

| Document | Role |
|----------|------|
| [SPEC.md](SPEC.md) | The product and technical specification (the source of truth) |
| [PLAN.md](PLAN.md) | The approved plan: layout, milestones, agreed spec changes (§4), quality gates |
| [PROGRESS.md](PROGRESS.md) | Running log: what's done, decisions taken, open items, next step |
| [adr/](adr/) | Architecture decision records (below) |
| [failure-modes/](failure-modes/) | For each component: how it fails, how we detect it, what we do instead, and the test that proves it |

## Decisions (ADRs)

| ADR | Decision | Status |
|-----|----------|--------|
| [0001](adr/0001-temporary-neon-postgres.md) | Neon Postgres for development | Superseded before use |
| [0002](adr/0002-row-level-security.md) | Tenant isolation with Postgres Row-Level Security | Accepted |
| [0003](adr/0003-clerk-identity-only.md) | Clerk for identity only; workspaces and roles in our DB | Accepted |
| [0004](adr/0004-provider-interfaces.md) | Every external service behind an interface with a fake | Accepted |
| [0005](adr/0005-local-docker-postgres.md) | Local Docker Compose Postgres (pgvector 0.8.1, pg16) | Accepted |
| [0006](adr/0006-m2-providers-vertex-docling.md) | Vertex AI (EU) for embeddings and LLM; Docling for parsing | Accepted |
| [0007](adr/0007-ingestion-jobs-celery.md) | Ingestion jobs on Celery with leases and a dead-letter table | Accepted |
| [0012](adr/0012-logbook-of-steps.md) | A logbook of steps in Postgres, to continue after a failure | Accepted |
| [0013](adr/0013-questions-continue.md) | Questions are stored and continue after a failure | Accepted |

## Failure-mode notes

| Component | File |
|-----------|------|
| The logbook, continuing after a failure | [failure-modes/runs.md](failure-modes/runs.md) |
| The live map | [failure-modes/map.md](failure-modes/map.md) |
| Tenancy, auth, identity, build | [failure-modes/tenancy.md](failure-modes/tenancy.md) |
| Ingestion (upload, jobs, versions, publish) | [failure-modes/ingestion.md](failure-modes/ingestion.md) |
| Parsing and OCR | [failure-modes/parsing.md](failure-modes/parsing.md) |
| Tag suggestions and confirmation | [failure-modes/tagging.md](failure-modes/tagging.md) |
| Embeddings | [failure-modes/embeddings.md](failure-modes/embeddings.md) |

## Keeping these docs current
- PROGRESS.md is updated at the end of every session (CLAUDE.md).
- When a milestone closes, update the status line above, the relevant section
  of architecture.md and api.md, and strike out what's done in gaps.md.
- A new ADR or failure-mode note gets a row in the tables above.
