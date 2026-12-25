# API reference (/v1, as built)

FastAPI also serves an interactive version at `http://localhost:8000/docs`
(OpenAPI at `/openapi.json`). Routers live in `backend/app/api/v1/`.

## Conventions

- **Auth:** every `/v1` route needs `Authorization: Bearer <token>`. That's a
  Clerk session JWT, or `fake|<sub>|<email>|<name>` when
  `AUTH_PROVIDER=fake` (local/test only).
- **Workspace routes** are under `/v1/workspaces/{workspace_id}`. If you
  aren't a member, or the workspace doesn't exist, you get **404**. The API
  never reveals whether another tenant's workspace exists.
- **Errors** are JSON with a `detail` message:

| Status | Meaning |
|--------|---------|
| 401 | missing or invalid token (`WWW-Authenticate: Bearer`) |
| 403 | member, but your role (or jurisdiction restriction) doesn't allow it |
| 404 | not found, or not yours |
| 409 | state conflict (duplicate, wrong status, overlap, last owner) |
| 413 | upload too large (`MAX_UPLOAD_MB`, default 50) |
| 415 | unsupported or empty file |
| 422 | validation error |

- **Every route has a cross-tenant test** in
  `backend/tests/tenancy/test_cross_tenant.py`. A new route without one
  fails the build.

Role sets used below:
- **any member**: owner, admin, policy_editor, agent, viewer, integrator;
- **managers**: owner, admin;
- **editors**: owner, admin, policy_editor. A policy editor restricted to
  certain jurisdictions can act only on versions within them.

## Account and workspaces (`tenancy.py`)

| Method | Path | Who | What |
|--------|------|-----|------|
| GET | `/v1/me` | signed in | Your user record and the workspaces you belong to (with role). Creates the user on first call |
| POST | `/v1/workspaces` | signed in | Create a workspace `{name}`; you become its owner. 201 |
| GET | `/v1/workspaces/{workspace_id}` | any member | Workspace details |

## Members (`tenancy.py`)

| Method | Path | Who | What |
|--------|------|-----|------|
| GET | `/v1/workspaces/{id}/members` | any member | Members with user, role, `jurisdiction_codes` |
| POST | `/v1/workspaces/{id}/members` | managers | Add `{email, role}` (set jurisdiction restrictions afterwards with PATCH). The person must have signed in once (404 otherwise); 409 if already a member |
| PATCH | `/v1/workspaces/{id}/members/{membership_id}` | managers | Change `role` and/or `jurisdiction_codes` (`null` clears them) |
| DELETE | `/v1/workspaces/{id}/members/{membership_id}` | managers | Remove a member. 204 |

Owner rules: only an owner can grant the owner role or change or remove an
owner. Removing or demoting the last owner returns 409. Every change writes
an audit event.

## Reference data and configuration (`knowledge.py`)

| Method | Path | Who | What |
|--------|------|-----|------|
| GET | `/v1/workspaces/{id}/jurisdictions` | any member | The jurisdiction tree (318 rows, global reference data) |
| GET | `/v1/workspaces/{id}/topics` | any member | Topics (defaults are seeded per workspace) |
| POST | `/v1/workspaces/{id}/topics` | managers | `{key, name, description?}`. Key is `^[a-z][a-z0-9_]*$`; 409 if it's a duplicate |
| GET | `/v1/workspaces/{id}/scope-fields` | any member | Custom scope dimensions |
| POST | `/v1/workspaces/{id}/scope-fields` | managers | `{key, name, allowed_values[1..100]}` |
| GET | `/v1/workspaces/{id}/glossary` | any member | Glossary terms |
| POST | `/v1/workspaces/{id}/glossary` | editors | `{term, synonyms[], language?}` |
| DELETE | `/v1/workspaces/{id}/glossary/{term_id}` | editors | 204 |

## Documents and versions (`knowledge.py`)

| Method | Path | Who | What |
|--------|------|-----|------|
| GET | `/v1/workspaces/{id}/documents` | any member | Documents with a summary of their latest version |
| POST | `/v1/workspaces/{id}/documents` | editors | Multipart: `file`, `title`, `language` (default `en`), `source?`. Creates the document and version 1, and queues ingestion. 201 |
| GET | `/v1/workspaces/{id}/documents/{document_id}` | any member | Document with all versions |
| POST | `/v1/workspaces/{id}/documents/{document_id}/versions` | editors | Multipart `file`: a new version. Uploading a file identical to an existing version of this document returns 409 |
| GET | `/v1/workspaces/{id}/versions/{version_id}` | any member | Version detail: pipeline status, parse report, tag suggestions, tags, dates |
| GET | `/v1/workspaces/{id}/versions/{version_id}/sections` | any member | Section preview (heading path, clause no., text, tables, overrides) |
| POST | `/v1/workspaces/{id}/versions/{version_id}/sections/{section_id}/split` | editors | `{parts: [{jurisdiction_code or null, units[]}]}`: one section per place (null = everyone). Each of the section's `units` must be used. Drafts only; tags must be confirmed again |
| PUT | `/v1/workspaces/{id}/versions/{version_id}/tags` | editors | Confirm tags: `{jurisdiction_code, scope{}, topic_id?, effective_from, effective_to?, sections[]}` (per-section overrides). Triggers embedding. 409 if the version is still processing or already published |
| POST | `/v1/workspaces/{id}/versions/{version_id}/publish` | editors | `{acknowledge_conflicts, acknowledge_places[], supersedes[]?, supplements[]?}`. 409 with `details.places` while a section names places other than its tag; tag or split it, or list its id in `acknowledge_places`. Leave a list out to keep the previous version's relations; send `[]` to end them. `supersedes` needs a shared topic (422). Only a `ready` draft can be published. Contradiction candidates must be acknowledged, and overlaps with other published versions return 409 (the previous open-ended version is closed automatically) |
| POST | `/v1/workspaces/{id}/versions/{version_id}/end` | editors | `{effective_to}`: the first day a published version no longer applies; null removes the date. 422 if not after its start, 409 if another version applies then |
| POST | `/v1/workspaces/{id}/versions/{version_id}/withdraw` | editors | `{reason}`: published by mistake, never used again (status `retired`). Returns `{version, reopened[]}`: earlier versions that apply again |
| POST | `/v1/workspaces/{id}/versions/{version_id}/retry` | editors | Continue a failed version, or an unfinished one nobody is working on (`stalled: true`), at the step that stopped |
| GET | `/v1/workspaces/{id}/versions/{version_id}/steps` | members | Every attempt at every processing step: status, counts, error |
| GET | `/v1/workspaces/{id}/coverage` | any member | Published sections and documents per jurisdiction × topic |
| GET | `/v1/workspaces/{id}/job-failures` | editors | Dead-letter records for failed ingestion jobs |

Accepted upload types: PDF, DOCX, HTML and Markdown. Uploads are capped at
`MAX_UPLOAD_MB` and `MAX_PAGES`.

## Retrieval (`retrieval.py`)

| Method | Path | Who | What |
|--------|------|-----|------|
| POST | `/v1/workspaces/{id}/retrieve` | any member | `{query, requester: {country?, state?, scope{}, event_date?}, limit?}`. Returns the policy text that applies to that person: `status` (`ok`, `needs_context`, `no_evidence`, or `only_overridden`: only a replaced rule answers, so a person must check), `check_override`, `clarify` (missing fields that would change the result), `hits`, `overridden` and a `trace` (`queries` searched, languages it couldn't translate into: `untranslated`). It finds text; it doesn't write an answer. With a reranker configured, text that doesn't help answer the question is dropped (`trace.reranked: true`); without one, `ok` doesn't mean the question is answered. 422 for an unknown country, state or scope value. The question is stored, and `question_id` finds it again. **503 `paused`** when a service is down: not a result, never "nothing found". It continues by itself; `error.details.question_id` says which one |
| GET | `/v1/workspaces/{id}/questions?status=&limit=` | whoever asked, agents, admins | Newest first. Status: `running`, `paused`, `done`, `failed` |
| GET | `/v1/workspaces/{id}/questions/{question_id}` | whoever asked, agents, admins | The question, every attempt at every step, and the result as it was given. `input` and `result` are null a year after it was finished |
| POST | `/v1/workspaces/{id}/questions/{question_id}/continue` | whoever asked, agents, admins | Continue at the step that stopped and return the result, like `/retrieve`. A finished question returns its stored result. 409 while someone is working on it |

## Live map (`runs.py`)

| Method | Path | Who | What |
|--------|------|-----|------|
| GET | `/v1/workspaces/{id}/map` | any member | Counts only: runs per step and status over the last 24 hours, versions waiting for a person, published passages by place |

## Outside /v1

| Path | Purpose |
|------|---------|
| `/healthz` | Liveness |
| `/docs`, `/redoc`, `/openapi.json` | API documentation |

Any other route outside `/v1` fails `test_no_unexpected_routes_outside_v1`.

## Not built yet (from SPEC §20)

These are planned for later milestones:
- `POST /v1/tickets/resolve` with SSE progress: M4;
- requesters: M3;
- feedback and the review inbox: M6;
- eval sets and runs: M5;
- analytics and API keys: M6;
- webhooks and channels: M7.

See [gaps.md](gaps.md).
