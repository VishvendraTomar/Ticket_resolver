# Progress

## Current milestone
**M3 — Retrieval: in progress** (branch `m3-retrieval`, started 2026-12-23).
M2 is complete: its live Vertex run passed on 2026-12-24.
**The system finds policy text. It doesn't write answers yet (M4).**

### M3 done
| Item | Where | Verified by |
|------|-------|-------------|
| Failure-mode notes | `docs/failure-modes/context.md`, `retrieval.md`, `precedence.md` | — |
| Requester context: country, state, scope, event date; jurisdiction chain | `app/context` | `test_context.py` |
| Hard filter in SQL: workspace, published, chain, scope, date | `app/retrieval/repo.py::allowed` | compared with an independent check for 84 requesters; deliberately breaking the country, date, scope or link filter fails the tests |
| Vector (exact) + keyword search (rare words only, ADR-0015), glossary synonyms, RRF, parent section, one reference hop | `app/retrieval` | `test_retrieval.py`, `test_fusion.py` |
| Precedence: `supersedes` sets a rule aside visibly; `supplements` keeps both | `repo.py::overrides` | `test_retrieval.py` |
| Asks for a missing state or worker type only when it would change the result | `service.py::_what_matters` | `test_retrieval.py` |
| `POST /v1/workspaces/{id}/retrieve` | `app/api/v1/retrieval.py` | cross-tenant case |
| Demos: Northwind questions; real public policies | `seed/demo_m3.py`, `seed/demo_real.py` | `test_demo_m3.py`; the real one is run by hand |

| Reranker as a judge: drops text that doesn't help, so "nothing covers this" is recognised. OpenAI, development only (ADR-0008) | `app/providers/reranker` | `test_reranking.py`; live run below |
| Question translated into the languages of the applicable policies; keywords only searched in their own language | `app/retrieval/translate.py`, `fusion.py::search_texts` | `test_translation.py`; live run below |
| Overrides cover topics, not documents; carried to new versions; judge flags a replaced rule that answers better (ADR-0009) | `repo.py::overrides`, `knowledge/service.py::_save_relations`, `retrieval/service.py` | `test_overrides.py`; real judge: 4 of 4 traps flagged in 2 runs, no false alarm on 12 Northwind questions |
| Sections with rules for several places are found and must be tagged, split or confirmed before publishing (ADR-0010) | `ingestion/places.py`, `knowledge/splitting.py`, `web/src/components/split-section.tsx` | `test_places.py` (knowledge and retrieval); 7 unseen handbook pages; tried in the browser |
| Policies are ended (still answer for earlier dates) or withdrawn (never used; the previous version takes over); coverage counts what applies today; unknown request fields are refused (ADR-0011) | `knowledge/service.py::end`, `::withdraw`, `core/schemas.py`, `web/src/components/stop-version.tsx`, migration 0003 | `test_lifecycle.py`, `test_coverage.py`, `test_retrieval.py`; tried in the browser |

### M3 left
1. Evidence score calibrated on the golden set; compare the judge with Cohere (production needs an EU-approved reranker). The judge is slow: about 10 s per question on the real policies.
2. Rest of query understanding with the small model: topic, sub-questions, rewrites, event date.
3. Requesters table with dated history; work location vs contracting entity per topic.
4. HNSW with iterative scan for large workspaces (search is exact today).
5. Golden set: v0 built (65 cases). v0 of a large set too (75). The ablation with the judge is missing (costs money). Vertex is connected; the Cohere key is still needed.

### Found with real policies (2026-12-23)
Fixed: files with accented letters refused at random (`uploads.py`); web menus indexed as
policy; sentences with links cut into pieces; "schedule must" read as a reference.
Open: FAQ pages whose questions
aren't headings (California) give vague sections.

With the fake (word-overlap) embeddings, the first result came from the expected document, or was
rightly empty, for 7 of 12 Northwind questions. That number says nothing about real models.

**With the OpenAI judge (2026-12-24, still fake embeddings): 11 of 12**, about 1,220 input and
155 output tokens per question. One question was corrected first: it asked for a hotel limit
Northwind doesn't have, and the judge rightly found nothing. The remaining miss: a contractor
is shown the EU leave minimum for employees, because `demo_m2` tags that document for everyone.
On real policies, English questions about French or German documents still miss: the search
has to find the text before the judge can see it, which needs real embeddings.

### Live run on Vertex (2026-12-24)
- Both live contract tests pass (embeddings, Gemini tag suggestions). `demo_m2` passes with
  both providers on Vertex; Gemini's country and topic matched ours for 15 of 15 versions
  (an easy case: most titles name the country).
- `demo_m3`, first result as expected: **9 of 12** with Vertex alone (the 3 misses have no
  policy to find), **11 of 12** with the judge.
- `demo_real` with the German PDFs: every result stayed inside the person's countries. With the
  judge, the English question about French leave finds the French rule first. The English
  question about German sick pay finds the German law second, after GitLab's own policy.
- **Finding: keyword search hurts questions asked in another language.** For "How many days of
  paid leave do I earn per month?" (France), vector search ranks the French rule 1st; the
  keyword list has 38 matches, none French, and fusion then puts GitLab's page on top.
  Fixed by translating the question (translation.md).
- **With translation, no judge:** the English questions about French leave and German sick pay
  both find the right country's law first. The first version pushed § 3 of the German leave act
  below § 7, because English words matched German text by accident; keywords are now searched
  only in their own language, and § 3 is first again. Northwind stays at 9 of 12 (the 3 misses
  have no policy to find). Cost: one Gemini call, about 2 s (median of 6; the first is slower).

## M2 delivered so far (PLAN §2, M2)
Decisions taken from the owner on 2026-11-25: Vertex AI `gemini-embedding-001`
at 768 dims (EU), small LLM = newest in-region Gemini Flash via LiteLLM,
Docling for PDF/DOCX/HTML/Markdown with OCR, stay on Clerk, Clerk deletion
webhook moved to M7b, live provider calls only in `@pytest.mark.live`.

| PLAN M2 item | Where | Verified by |
|--------------|-------|-------------|
| Failure-mode docs first | `docs/failure-modes/ingestion.md`, `parsing.md`, `tagging.md`, `embeddings.md` | every cited test exists (checked by script) |
| Provider decisions + residency findings | ADR-0006; Celery jobs ADR-0007 | — |
| Tables: jurisdictions (318 ISO rows: GLOBAL, EU, countries, US states, DE Länder), topics (defaults), scope_fields, documents, document_versions, version_relations, sections, section_refs, chunks, chunk_embeddings, glossary_terms, job_failures; membership jurisdiction restrictions | migration `0002_knowledge_base` | catalog tests (FORCE RLS everywhere; jurisdictions read-only for app_user); upgrade/downgrade round trip |
| Constraints: no overlapping published versions (EXCLUDE gist), nothing published without jurisdiction/dates/confirmed tags, cascade from version, dims CHECK | migration 0002 | `test_constraints.py` (bypassing the API) |
| Providers behind interfaces with fakes: storage (memory/local/GCS), parser (fake/Docling), embeddings (fake/Vertex via LiteLLM, wrapped by a validator: token budget, retries, dims, L2 norm), LLM (fake/Vertex via LiteLLM) | `app/providers/*` | unit tests; GCS against fake-gcs-server; opt-in live Vertex contract tests (not yet run: no credentials) |
| Celery: idempotent lease-based jobs, retries with backoff, `job_failures` dead-letter, retry endpoint, time limits | `app/ingestion/pipeline.py`, `workers/` | `test_pipeline.py`; real worker run over Redis |
| Pipeline: hash/dedupe → Docling parse → OCR confidence → sections (heading path, clause no.) → 300–500-token chunks (tables/clauses never split) → cross-refs → AI tag suggestions → human confirm → context headers → embeddings with reuse → tsvector → ready → publish | `app/ingestion/*`, `app/knowledge/service.py` | `test_chunking.py`, `test_tagging.py`, `test_parsing.py`, `test_versions.py`; scanned-PDF OCR test passes with Docling models |
| Parse report, section preview, contradiction candidates at publish (PLAN §4.9), coverage map | service + API + web | `test_versions.py`, `test_coverage.py`, browser smoke run |
| API: 20 routes under `/v1/workspaces/{id}` | `app/api/v1/knowledge.py` | a cross-tenant case for every route (31 cases total) |
| Web: documents + upload, document versions, version review (parse report, sections, tag form prefilled from suggestions, per-section overrides, publish with conflict acknowledgement, retire, retry), coverage map, policy-editor jurisdiction limits | `web/src/app/w/[workspaceId]/…` | lint, typecheck, 15 unit tests, build; Playwright smoke run (10 steps) through API + real worker + Docling |
| Seed: Northwind Global corpus (14 docs; GLOBAL, EU, DE + DE-BY annex, FR, ES, GB, IN, US-CA, US-NY) from official sources with URL + retrieval date per clause; override, supplement, mid-year change, cross-reference | `seed/northwind/`, `seed/demo_m2.py` | demo: 9 checks pass in-process, through a real Celery worker, and as a db test in CI |
| Compose: `worker` (Celery + Docling) and `fake-gcs` | `compose.yaml` | compose config check |

### Test status (2026-11-25, commit before this one)
- Backend: **197 passed, 3 skipped** (2 live Vertex tests, 1 Docling-models
  OCR test that passes locally with `DOCLING_MODELS=1`). ruff, format, mypy
  strict (app + workers) clean.
- Web: 15 Vitest tests; lint, typecheck, build clean.
- CI: `backend`, `web` and `images` (full-stack smoke) green since 8a7c1e5.

### Bugs found and fixed along the way
- Docling's RapidOCR needs `onnxruntime`, which Docling doesn't install:
  every scanned PDF would have failed. Found by the OCR test; dependency added.
- Web forms stayed in "Uploading…" after navigating back (Next keeps pages
  mounted with state). Found by the browser smoke run; forms reset.
- Eager-mode Celery retries raised `Retry` into the API; retries now run
  inline in eager mode.
- Demo re-run picked the latest version instead of v1 for multi-version docs.

## M2 — what's left
1. ~~Fix the red CI `images` job~~ — **done 2026-11-28** (8a7c1e5):
   `backend/Dockerfile` now copies `workers/`; the full-stack smoke
   (compose app profile + `demo_m2.py` through the containerised worker)
   passes in CI. `tests/unit/test_dockerfile.py` fails if a top-level
   package is missing from the image.
2. **Done 2026-12-24:** run the live Vertex tests
   (`RUN_LIVE=1 VERTEX_PROJECT=… uv run pytest tests/live -m live`), and the
   M2 demo with `EMBEDDINGS_PROVIDER=vertex LLM_PROVIDER=vertex`.
3. ~~Then mark M2 complete~~ — done 2026-12-24.

## M1 delivered (PLAN §2, M1)
| PLAN M1 item | Where | Verified by |
|--------------|-------|-------------|
| uv, ruff, mypy strict, pytest-asyncio, pre-commit | `backend/pyproject.toml`, `.pre-commit-config.yaml` | CI `backend`; `pre-commit run --all-files` |
| compose: postgres (pg16 + pgvector 0.8.1), redis, api, web | `compose.yaml` (api/web/migrate under `--profile app`), Dockerfiles | CI `images`; full stack in containers passed the browser smoke run and the demo |
| core: settings, async engine, JSON logs + request id, Sentry | `backend/app/core/` | unit tests |
| tables: workspaces, users, memberships (6 roles), append-only audit_events | migration `0001_tenancy_rls` | catalog + RLS tests; upgrade → downgrade → upgrade in CI |
| RLS: owner migrates, app_user NOBYPASSRLS, ENABLE + FORCE, transaction-local context | migration 0001, `app/core/db.py`, ADR-0002 | `test_catalog.py`, `test_rls.py` |
| catalog test: tenant table without RLS + FORCE + policy fails | `tests/tenancy/test_catalog.py` | CI |
| cross-tenant suite over every route, fails if a route has no case | `tests/tenancy/test_cross_tenant.py` | CI |
| auth: AuthVerifier, Clerk JWT (JWKS) + fake; orgs/roles in our DB | `app/providers/auth/`, ADR-0003 | `test_auth.py`, `test_config.py` |
| API: create workspace, members list/add/remove/change role, `/v1/me`, RBAC | `app/api/v1/tenancy.py`, `app/tenancy/` | `test_members.py`, cross-tenant suite |
| web: Next.js shell, sign-in, workspace switcher, members page | `web/` | CI `web` (lint, typecheck, 14 unit tests, build); browser smoke run |
| CI: ruff, mypy, pytest with a Postgres service, web lint + typecheck + build | `.github/workflows/ci.yml` | green on every push to main |
| docs: failure-modes/tenancy.md; ADRs | `docs/failure-modes/tenancy.md` (28 rows, every cited test checked); ADR-0002 RLS, 0003 auth, 0004 provider interfaces, 0005 local Docker Postgres (0001 Neon: superseded) | review |
| demo: two workspaces, users in each, A can't see B | `seed/demo_m1.py` (also runs as a db test in CI) | 15 checks: API and raw SQL as app_user |

### Final test status (2026-11-25, commit 571dc53)
- Backend: **86 passed, 0 skipped** locally and in CI. That's 47 offline
  plus 39 against Postgres: RLS, catalog, cross-tenant for every route,
  member rules, and the demo. ruff and mypy strict are clean.
- Web: 14 Vitest tests; lint, typecheck and build are clean.
- CI: `backend`, `web` and `images` all green
  (run 45627823575).
- Browser smoke run (Playwright, headless Chromium, not in CI): 12 steps
  pass against both native dev servers and the containerised stack.

### Fixes found along the way
- Test emails used the reserved `.test` TLD, so every add-member returned
  422. Tests now use `example.com`; production validation is unchanged.
- The migration couldn't be rolled back, because policies depended on
  `memberships`. Fixed, and CI now runs the round trip.
- An empty `CLERK_AUTHORIZED_PARTIES` disabled the `azp` check. It's now
  required outside local/test.
- `post-create.sh` fallback used `ensurepip -q`, which isn't a valid flag.
  Fixed; it was caught when the same fallback ran in the API Dockerfile.

## Decisions made — review
Reversible choices made without asking, under the M1 close-out
instructions. Each is easy to change.
- **Web auth selection:** Clerk if `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` is
  set, else the fake dev sign-in (`NEXT_PUBLIC_AUTH_PROVIDER` overrides). A
  yellow banner marks fake mode. The backend is the real guard: it refuses
  fake tokens outside ENVIRONMENT=local/test.
- **No Next.js `proxy.ts` (ex-middleware); Clerk client-side only:** the
  browser calls FastAPI directly with a bearer token. `<ClerkProvider>` is
  rendered only with a key; without one, Clerk would start "keyless" mode and
  contact Clerk.
- **One repo-root `.env`** for API, Compose and web. `next.config.ts` loads
  it, and only `NEXT_PUBLIC_*` reach the browser. Each password is stored
  once (`POSTGRES_PASSWORD`, `APP_DB_PASSWORD`) and the URLs are built with
  `${VAR}`.
- **Client-side data fetching** with a small `useQuery` hook, not TanStack
  Query or server components, because tokens live client-side. Revisit when
  pages get heavier.
- **Fake sign-in identity:** subject `dev_<email-slug>` in localStorage, so
  the same email is always the same person.
- **Kept Next 16 scaffold defaults** `cacheComponents` + `partialPrefetching`.
  Side effect: the previous route stays mounted but hidden (React
  `<Activity>`).
- **Vitest** for web unit tests. The browser e2e was a one-off Playwright
  run, not in the repo or CI (failure mode #25).
- **Versions:** the newest releases older than two weeks: Next 16.4.6,
  @clerk/nextjs 7.9.25, shadcn 4.23.0, Vitest 5.1.0; actions checkout
  v7.0.1, setup-uv v10.3.3, setup-node v7.1.0, all SHA-pinned.
  `@types/node` 24 to match Node 24 LTS.
- **Compose `app` profile:** api/web/migrate run only with
  `--profile app`, so plain `docker compose up -d` and the devcontainer stay
  fast and leave ports 3000/8000 to native dev servers.
- **Owner credentials only in `migrate`:** the `api` container gets an
  explicit env list (no `env_file`) with app_user only.
- **Dockerfile pip fallback:** the API image tries `uv sync` and falls back
  to pip with the same hash-locked set (the Codespace uv TLS issue below also
  hits `docker build`). On GitHub the uv path is used.
- **pre-commit with local hooks only** (ruff, format, mypy, eslint, web
  typecheck, a `.env` guard), using the project's pinned tools. It's
  installed outside the project's dependencies, so `uv.lock` is unchanged.
- **CI concurrency:** superseded PR runs are cancelled; every push to main
  runs to completion.
- **Dependabot:** weekly for actions, uv (backend), npm (web) and Docker base
  images, with minor/patch updates grouped. Its first PR (setup-uv 10.3.3 →
  10.4.0) is open and unmerged. 10.4.0 was five days old, so I left it for
  you.

### M2 decisions (reversible)
- **Small LLM = `gemini-3.5-flash` in `europe-west3`**: the newest Flash with
  *in-country* (Frankfurt) processing. `gemini-3.8-flash` is newer but only
  processed in the EU multi-region; switching is one env var (ADR-0006).
- **`gemini-embedding-001` can't be processed in a single country**: Google
  lists EU-multi-region processing only. Default location `europe-west4`.
  If Germany-only processing is required, that model can't do it.
- **Torch from the CPU-only index** (no CUDA), Docling's RapidOCR with onnxruntime.
- **Embedding reuse is workspace-wide** (same text hash + model), not per document.
- **Publishing auto-closes the previous open-ended version** of the same
  document/jurisdiction/scope at the new start date (audited); other overlaps → 409.
- **Contradiction check at publish is deterministic** (same topic, overlapping
  chain and dates); publishing needs explicit acknowledgement. LLM check in M4.
- **Token counts are a conservative estimate** (words × 1.3), not Gemini's tokenizer.
- **Migration 0002 was edited in place** (lease columns) since it was never deployed.
- **`uv` network workaround in this Codespace:** the post-quantum TLS
  ClientHello is dropped on this network path (confirmed with `openssl
  s_client`). A system-wide MSS clamp was refused by the sandbox, so `uv lock`
  ran through a local user-space proxy that clamps TCP segment size (scratch
  file, not in the repo). CI and fresh environments don't need it.

## Open items
- **Clerk user-deletion webhook (not built; moved to M7b, before public
  sign-up, per owner).** Deleting a user in Clerk
  doesn't remove or disable our `users` row or their memberships; they just
  can't sign in. Needs a signature-verified webhook endpoint (its own signing
  secret, a new env var) that removes memberships, keeps the audit trail,
  and handles last-owner workspaces. Ties into GDPR erasure (M6). See
  failure-modes/tenancy.md, "Not covered yet".
- **Clerk never exercised for real.** No keys yet. Token verification is
  unit-tested with locally signed JWTs, and the web app builds in Clerk mode
  with a dummy key. You'll add the keys to `.env`; then test a real sign-in.
- **Invitations:** add-member requires the person to have signed in once
  (404 otherwise). Invites for new people are planned for M6.
- **Browser e2e in CI:** add Playwright when the web app grows past the shell.
- **uv ↔ PyPI TLS stall in this Codespace:** `uv sync` connects over TCP
  but the TLS handshake times out, while curl/pip (OpenSSL) work. Worked
  around in `post-create.sh` and the API Dockerfile (pip with the same
  hash-locked set). Cause not confirmed; retry plain `uv sync` in a fresh
  Codespace.
- **The devcontainer itself hasn't been built yet.** Its setup script's
  steps were each run here; the next Codespace is the real test.
- **Cloud SQL:** the owner role there isn't a superuser. Re-check the
  SECURITY DEFINER lookup and the catalog test at deployment (ADR-0002).

## Before M3 — owner decisions (2026-12-10)
1. **EU multi-region processing: accepted** for `gemini-embedding-001` and
   Gemini Flash. Vertex project + credentials are still to come.
2. **Reranker: Cohere Rerank confirmed.** An API key is needed for live runs.
3. **Golden set: built on Northwind, approved.** The owner reviews the corpus
   and the cases later, so the cases stay marked unreviewed until then.
4. **Go-ahead for M3 given**, with M2's live Vertex run carried forward
   (it can't run until credentials exist). M2 stays "built, live run pending".

## Next step
**[RECOVERY.md](RECOVERY.md) (approved 2026-12-24):** continuing after a failure, handing off, a live map.
It comes before the rest of M3 and moves parts of M4 and M6 forward.
- **Step 1, documents: done.** `app/runs`, migration `0004_runs`, ADR-0012, failure-modes/runs.md. Fixes
  documents that stayed stuck after a crash or a dropped connection.
- **Step 2, questions: done (2026-12-25).** `app/questions`, migration `0005_questions`, ADR-0013. An
  outage answers 503 `paused` instead of a bare 500, and the question continues at the step that stopped,
  by itself or with `/questions/{id}/continue`. Tried with real processes: the API was killed during the
  search, and the worker finished the question.
- **Questions are private, and never deleted while unresolved (2026-12-25).** Finished ones keep their
  text for a year. A period per company and country, set by an admin, comes with tickets in M4.
- **Step 3, the live map: done (2026-12-25).** `/w/{id}/map`, `app/runs/overview.py`, failure-modes/map.md.
  Tried in the browser: a question moving through the steps, an outage and "Continue", a lost connection.
- **Step 4, break switches and golden set: done (2026-12-26).** `eval/run_golden.py`, 65 questions,
  `app/evaluation`, `BREAK_FILE` (`app/providers/breaker.py`), failure-modes/evaluation.md. Real models:
  59 of 65, no passage for the wrong person ([report](../eval/reports/m3-golden.md)). **It can't judge the search**:
  Northwind is too small ([broken steps](../eval/reports/m3-broken-steps.md)), so the M3 gate stays open.
- Pull request #20 (`m3-retrieval` to `main`) ran CI for the first time on 2026-12-26, at `ea73831`: all three jobs
  passed, Docker images and the full stack included.
- **Large golden set: done (2026-12-26).** 15 real pages, 53 questions (`--set real`). Search by meaning alone beats
  our mix with word search (47 against 41 of 47, no judge):
  [comparison](../eval/reports/real-search-comparison.md). Tables too big to embed are cut between rows (ADR-0014).
- **Paid models: ask first.** Half of the Vertex cap is used (2026-12-26). `run_golden.py` only uses saved answers
  unless `--paid` is given.
- **Step 5: next.** Word search decided (rare words only, 69 of 69). Then: does the owner want translation switched off?; the date from the question's text; ask back only if the judge says the missing fact matters;
  requesters with history.

The worker now needs `-B` and the queue `resolution` (see CLAUDE.md), or stopped work waits for the button.

Then, as before: requesters with dated history (M3 left, item 3; moved up because the owner asked for up-to-date user information), then the rest of query understanding. Open questions for the owner:
- Vertex: connected through ADC (2026-12-24). The owner set a monthly spend cap on Vertex AI, so calls stop when it is reached.

## Docs
- 2026-11-28: added `docs/README.md` (index), `architecture.md`, `api.md`,
  `development.md` and `gaps.md`, describing the system as built (M1 + M2).

## Notes
- ADR numbering is shifted by one from PLAN M1, because 0001 went to Neon.
- FastAPI 0.165 nests included routers lazily, so route enumeration uses
  `fastapi.routing.iter_route_contexts` (guarded by a test).
- sentry-sdk 3 replaced `send_default_pii` with `data_collection`. We
  disable user info, bodies, DB query data and frame variables.
- `web/AGENTS.md` is generated by Next.js and points coding agents at the
  version-matched docs in `node_modules/next/dist/docs/`. Committed on
  purpose, since `next dev` re-creates it.
