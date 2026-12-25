# Architecture (as built: M1 + M2)

This describes the system **as it exists in the code today**. The full
target design is in [SPEC.md](SPEC.md) and [PLAN.md](PLAN.md); what's missing
is in [gaps.md](gaps.md).

## 1. Components

```mermaid
flowchart LR
    subgraph Browser
        WEB["Web app<br/>Next.js 16 · TypeScript · shadcn/ui"]
    end
    CLERK["Clerk<br/>(identity only)"]

    subgraph Backend["backend/ (Python 3.12)"]
        API["FastAPI /v1<br/>auth · RBAC · workspace context"]
        WRK["Celery worker<br/>queues: ingestion, maintenance"]
        PROV["Provider interfaces<br/>auth · storage · parser · embeddings · llm"]
    end

    PG[("PostgreSQL 16 + pgvector 0.8.1<br/>Row-Level Security")]
    REDIS[("Redis<br/>Celery broker")]
    STORE[("File storage<br/>memory · local · GCS")]
    VERTEX["Vertex AI (EU)<br/>gemini-embedding-001 · Gemini Flash"]

    WEB -- "sign-in" --> CLERK
    WEB -- "Bearer JWT" --> API
    API -- "JWKS verify" --> CLERK
    API -- "app_user, RLS-scoped" --> PG
    API -- "enqueue" --> REDIS
    REDIS --> WRK
    WRK -- "app_user, RLS-scoped" --> PG
    API --> PROV
    WRK --> PROV
    PROV --> STORE
    PROV -. "live only; fakes by default" .-> VERTEX
```

| Component | Code | Runs as |
|-----------|------|---------|
| API | `backend/app/` (`main.py`, `api/v1/`) | `uvicorn app.main:app`; compose service `api` |
| Worker | `backend/workers/` (`celery_app.py`, `tasks.py`) calling `app/ingestion/pipeline.py` | compose service `worker` (Docling runs here, not in the API) |
| Migrations | `backend/alembic/versions/0001_tenancy_rls.py`, `0002_knowledge_base.py` | one-shot compose service `migrate`, the only one with owner credentials |
| Web | `web/src/` | `npm run dev`; compose service `web` |
| Database | Postgres 16 + pgvector (`pgvector/pgvector:0.8.1-pg16`) | compose service `postgres` |
| Broker | Redis | compose service `redis` |
| GCS emulator | fake-gcs-server | compose service `fake-gcs` (for the GCS storage test) |

Backend package layout:

```
app/
  core/        settings, async engine + RLS context, JSON logging, errors, token estimate
  tenancy/     workspaces, users, memberships, roles, the workspace-access dependency
  knowledge/   jurisdictions, topics, scope fields, glossary, documents, versions,
               publish/end/withdraw, coverage, uploads
  ingestion/   pipeline, sectioning, chunking, cross-references, context headers, tagging
  providers/   auth, storage, parser, embeddings, llm: each has base.py (Protocol),
               fake.py, and a vendor implementation
  api/v1/      routers only: tenancy.py, knowledge.py
workers/       Celery app and thin tasks
```

Rule: routers and tasks contain no business logic. They call `service.py`
functions, which take the session and the caller's `WorkspaceAccess`.

## 2. Tenant isolation

Details: [ADR-0002](adr/0002-row-level-security.md),
[failure-modes/tenancy.md](failure-modes/tenancy.md).

- **Two database roles.** The owner role runs migrations only. The app
  (API and worker) connects as `app_user`: `LOGIN NOSUPERUSER NOBYPASSRLS
  NOCREATEDB NOCREATEROLE NOINHERIT`, created by migration SQL, owns no tables.
- **Every tenant table** has `workspace_id`, `ENABLE` + `FORCE ROW LEVEL
  SECURITY`, and a policy on `app_current_workspace_id()`.
- **Context is transaction-local.** `set_context()` in `app/core/db.py` calls
  `set_config('app.workspace_id', …, true)` (and `app.user_id`,
  `app.auth_subject`). Commit or rollback clears it, so it can't leak through
  the connection pool. No context means zero rows (fail closed).
- **Membership is checked once**, in the `enter_workspace` dependency every
  workspace route uses. "Not a member" and "doesn't exist" both return 404.
- **The worker uses the same helper**: `pipeline.py` sets the workspace
  context before touching tenant rows.
- **Reference data:** `jurisdictions` is global and read-only for `app_user`.
- **Audit log:** `audit_events` is append-only (privileges revoked, plus
  triggers on UPDATE, DELETE and TRUNCATE).
- **Guards in the build:**
  - a catalog test fails if any table with `workspace_id` lacks RLS + FORCE + a policy;
  - a test fails if `app_user` can bypass RLS or owns anything;
  - the cross-tenant suite has a case for every `/v1` route and fails if a new route has none;
  - CI sets `REQUIRE_DB_TESTS=1`, so a missing database fails instead of skipping.

### Request flow

```mermaid
sequenceDiagram
    autonumber
    participant W as Web
    participant A as FastAPI
    participant D as Postgres (app_user)
    W->>A: GET /v1/workspaces/{id}/documents (Bearer JWT)
    A->>A: verify JWT (RS256, JWKS, iss, exp/nbf, azp)
    A->>D: BEGIN; set app.auth_subject; resolve user → set app.user_id
    A->>D: membership of {id}? (role, jurisdiction restrictions)
    alt not a member / no such workspace
        A-->>W: 404
    else member
        A->>D: set app.workspace_id = {id}
        A->>D: SELECT … (RLS filters to this workspace)
        A-->>W: 200
    end
    A->>D: COMMIT (context cleared)
```

## 3. Identity and roles

- **Clerk verifies identity only** ([ADR-0003](adr/0003-clerk-identity-only.md)).
  Users are created in our DB on first sign-in. Workspaces, memberships and
  roles live only in Postgres.
- **Fake auth** (`fake|sub|email|name` tokens) exists for local development and
  tests. The API refuses to start with it outside `ENVIRONMENT=local/test`.
  `CLERK_AUTHORIZED_PARTIES` is required with Clerk outside local/test.
- **Roles:** owner, admin, policy_editor, agent, viewer, integrator.

| Capability | Who |
|------------|-----|
| Manage members | owner, admin (only an owner grants or touches the owner role; the last owner can't leave or be demoted) |
| Topics, scope fields | owner, admin |
| Documents, versions, tags, publish, end, withdraw, retry, glossary, job failures | owner, admin, policy_editor |
| Restricted policy editor | limited to `memberships.jurisdiction_codes` (and their descendants) |
| Read the knowledge base and coverage | every member |

## 4. Knowledge base and ingestion (M2)

Details: [ADR-0006](adr/0006-m2-providers-vertex-docling.md),
[ADR-0007](adr/0007-ingestion-jobs-celery.md), and the failure-mode notes for
ingestion, parsing, tagging and embeddings.

```mermaid
flowchart LR
    UP["Upload<br/>PDF · DOCX · HTML · MD"] --> H["hash + store<br/>(identical file → reuse)"]
    H --> Q["queue job<br/>(Celery, leased)"]
    Q --> P["parse (Docling)<br/>tables as Markdown, OCR + confidence"]
    P --> S["sections<br/>heading path · clause no."]
    S --> C["chunks 300–500 tokens<br/>tables/clauses never split"]
    C --> R["cross-references<br/>(section_refs)"]
    R --> T["AI tag suggestions<br/>jurisdiction · scope · topic"]
    T --> HUM{"editor confirms tags<br/>(per-section overrides)"}
    HUM --> HDR["context headers"]
    HDR --> E["embed in batches<br/>reuse by content hash"]
    E --> TS["tsvector"]
    TS --> READY["ready"]
    READY --> PUB{"publish<br/>(contradiction candidates acknowledged)"}
```

- **Two status fields on a version:**
  - `pipeline_status`: queued → parsing → tagging → awaiting_review → embedding → ready, or failed;
  - `status`: draft → published → retired (withdrawn). A policy that ended stays published, with an end date (ADR-0011).
- **Jobs** are keyed by version id and continue where they stopped (ADR-0012):
  each step (read, split, tag, embed) is recorded in `run_steps`, and finished
  ones are reused. A job claims a two-minute lease (`pipeline_run_id`,
  `pipeline_lease_until`), renews it while it runs, does slow work outside any
  transaction, and writes only if it still holds the lease. A check every
  minute queues documents whose worker died. Retries use backoff. A final failure lands in `job_failures` (the dead-letter table),
  and editors can retry from the UI.
- **Tag suggestions are never published automatically.** Publishing requires
  confirmed tags, a jurisdiction and an effective-from date. The database
  enforces this with a CHECK.
- **No overlapping published versions** for the same document, jurisdiction
  and scope: an `EXCLUDE USING gist` constraint on the date range. Publishing
  automatically closes the previous open-ended version at the new start date
  (audited); any other overlap returns 409.
- **The contradiction check at publish is deterministic.** It lists other
  published sections with the same topic, an overlapping jurisdiction chain
  and overlapping dates, and the editor must acknowledge them before
  publishing.
- **Sections can narrow the version's jurisdiction, scope and topic** (PLAN
  §4.2). For example, a "DE-BY annex" inside a German handbook.
- **Coverage map:** published sections per jurisdiction × topic.

### Embeddings
- They live in a `chunk_embeddings(chunk_id, model, dims, embedding,
  content_hash)` table, not as a column on chunks, so two models can coexist
  (PLAN §4.6).
- Each production model gets one partial HNSW index. Today there is one:
  `vertex/gemini-embedding-001@768`, cosine.
- A validating wrapper checks the token budget, dimensions and L2 norm, and
  retries.
- Embeddings are reused across the whole workspace when the same text hash
  and model come up again.

## 5. Data model

| Table | Purpose | Tenant (RLS) |
|-------|---------|--------------|
| workspaces | A customer workspace | yes (by id) |
| users | People known from sign-in | account-level policies |
| memberships | User × workspace, role, optional `jurisdiction_codes` | yes |
| audit_events | Append-only log of changes | yes |
| jurisdictions | 318 ISO rows: GLOBAL, EU, countries, US states, DE Länder (tree via `parent_code`) | no (global, read-only) |
| topics | Per-workspace topics (seeded defaults: leave, sick pay, parental leave, notice, payroll, expenses, …) | yes |
| scope_fields | Custom dimensions, e.g. worker_type ∈ {employee, contractor} | yes |
| glossary_terms | Synonyms ("PTO" = "annual leave") | yes |
| documents | Title, source, language | yes |
| document_versions | File, hash, parse report, tag suggestions, jurisdiction, scope, topic, dates, status, lease | yes |
| version_relations | supersedes / supplements | yes |
| sections | Heading path, clause number, text, optional narrowing tags | yes |
| section_refs | Cross-references ("see Annex B") | yes |
| chunks | Text, context header, content hash, tsvector, denormalised filter fields | yes |
| chunk_embeddings | One row per chunk × model | yes |
| questions | The question, the facts sent with it, the day it was asked, status, tries, lease. Content removed a year after it was finished | yes |
| runs, run_steps | The logbook: every attempt at every step of a version or a question | yes |
| job_failures | Dead-letter records for failed jobs | yes |

Indexes worth knowing about:
- `ix_chunks_filter (workspace_id, version_status, jurisdiction_code)`;
- GIN on `chunks.tsv`;
- the per-model HNSW index on embeddings;
- `ix_chunk_embeddings_reuse (workspace_id, model, content_hash)`.

## 6. Providers

Every external service sits behind an interface with a fake implementation
([ADR-0004](adr/0004-provider-interfaces.md)). The tests use the fakes and run
offline.

| Provider | Interface | Implementations | Selected by |
|----------|-----------|-----------------|-------------|
| Auth | `AuthVerifier` | fake, Clerk (JWKS) | `AUTH_PROVIDER` |
| Storage | storage base | memory (tests), local (dev), GCS (EU bucket) | `STORAGE_PROVIDER` |
| Parser | parser base | fake, Docling (PDF/DOCX/HTML/MD, RapidOCR via onnxruntime) | `PARSER_PROVIDER` |
| Embeddings | embeddings base + validating wrapper | fake, Vertex via LiteLLM (`europe-west4`) | `EMBEDDINGS_PROVIDER` |
| LLM (small) | llm base | fake, Vertex Gemini Flash via LiteLLM (`europe-west3`) | `LLM_PROVIDER` |

## 7. Web app

Next.js App Router. It fetches data client-side, sending the token as a
Bearer header straight to FastAPI. It uses Clerk when a publishable key is
set; otherwise it shows a development sign-in with a yellow banner.

| Route | Screen |
|-------|--------|
| `/sign-in` | Sign-in (Clerk or dev) |
| `/` | Workspace list / redirect |
| `/workspaces/new` | Create workspace |
| `/w/[workspaceId]/members` | Members: add, change role, remove |
| `/w/[workspaceId]/documents` | Documents list and upload |
| `/w/[workspaceId]/documents/[documentId]` | Document versions, add version |
| `/w/[workspaceId]/versions/[versionId]` | Parse report, sections, tag form, overrides, publish / end / withdraw / retry |
| `/w/[workspaceId]/coverage` | Coverage map (jurisdiction × topic) |

## 8. Seed data and demos

- `seed/northwind/`: the "Northwind Global" corpus. It has 14 documents across
  GLOBAL, EU, DE (plus a DE-BY annex), FR, ES, GB, IN, US-CA and US-NY,
  written from official sources with a URL and retrieval date per clause. It
  includes an override, a supplement, a mid-year change and a cross-reference.
- `seed/demo_m1.py`: two workspaces and 15 isolation checks (API and raw SQL).
- `seed/demo_m2.py`: ingests the corpus end to end and runs 9 checks. It runs
  in-process, through the containerised worker in CI, and as a db test.
