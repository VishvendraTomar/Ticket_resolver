# Development guide

## Prerequisites
- Docker (with Compose v2)
- [uv](https://docs.astral.sh/uv/). It installs Python 3.12 from `backend/.python-version`.
- Node 24 LTS for `web/`

The easiest route is a **GitHub Codespace** or the devcontainer.
`.devcontainer/post-create.sh` does the following:
- writes a local `.env` with random passwords;
- installs the backend and web dependencies;
- starts Postgres and Redis;
- runs the migrations;
- installs the git hooks.

## Without Docker (Windows, small laptops)

Docker is only used for Postgres and Redis. For backend work, tests and the demos
you need just Postgres 16 with pgvector 0.8 or later. conda-forge has both for Windows:

```bash
micromamba create -p <dir>/pg -c conda-forge "postgresql=16" "pgvector>=0.8"
initdb -D <dir>/pgdata -U owner -W -A scram-sha-256 -E UTF8 --locale=C
pg_ctl -D <dir>/pgdata -l <dir>/pg.log start && createdb -U owner ticket_resolver
```

- Set `CELERY_TASK_ALWAYS_EAGER=true`: jobs run inside the API, so no Redis or worker.
- If the repo is in OneDrive or Dropbox, set `UV_PROJECT_ENVIRONMENT` to a folder
  outside it. The virtualenv is several GB and would be synced.

## First run (by hand)

```bash
cp .env.example .env            # set POSTGRES_PASSWORD and APP_DB_PASSWORD; AUTH_PROVIDER=fake locally
docker compose up -d            # postgres (pg16 + pgvector 0.8.1), redis, fake-gcs

cd backend
uv sync
uv run alembic upgrade head     # tables, RLS, app_user role, jurisdictions, default topics
uv run uvicorn app.main:app --reload                                   # API on :8000
uv run celery -A workers.celery_app worker -Q ingestion,resolution,maintenance -B -s /tmp/celerybeat-schedule   # worker; -B also continues stopped documents and questions (on Windows, run `celery -A workers.celery_app beat` separately)

cd ../web
npm ci
npm run dev                     # http://localhost:3000
```

**Without a worker:** set `CELERY_TASK_ALWAYS_EAGER=true` (local/test only)
and ingestion runs inside the API process instead.

**Without Clerk keys:** the web app shows a development sign-in. Enter any
email to sign in as that person.

## Everything in containers

```bash
docker compose --profile app up -d --build
```

The `app` profile adds four services:
- `migrate`: one-shot, and the only service with owner credentials;
- `api` on :8000;
- `worker`: Celery with Docling;
- `web` on :3000.

Plain `docker compose up -d` starts only the data services, which leaves
ports 3000 and 8000 free for native dev servers.

## Demos

```bash
cd backend
uv run python ../seed/demo_m1.py                 # two workspaces, 15 isolation checks
uv run python ../seed/demo_m2.py                 # ingest the Northwind corpus, 9 checks (in-process)
uv run python ../seed/demo_m2.py --api-url http://localhost:8000   # through a running API + worker
```

## Tests and checks

```bash
cd backend
uv run pytest                          # unit + DB tests (needs Postgres from compose)
uv run ruff check . ../seed && uv run ruff format --check .
uv run mypy app workers                # strict

cd web
npm run lint && npm run typecheck && npm test && npm run build

pre-commit run --all-files             # same as the git hooks
```

| Marker / flag | Effect |
|---------------|--------|
| `@pytest.mark.db` | Needs `DATABASE_URL` and `APP_DATABASE_URL`; skipped with a reason if they're missing |
| `REQUIRE_DB_TESTS=1` | Missing DB config **fails** instead of skipping (CI sets this) |
| `@pytest.mark.live`, `RUN_LIVE=1` | Real provider calls (Vertex). Off by default; needs credentials |
| `DOCLING_MODELS=1` | Runs the scanned-PDF OCR test that needs Docling's models downloaded |

Test layout:

| Folder | What's tested |
|--------|---------------|
| `tests/unit/` | config, auth verifiers, roles, providers, Dockerfile completeness |
| `tests/tenancy/` | catalog (RLS on every table), raw-SQL RLS, cross-tenant suite for every route, member rules, M1 demo |
| `tests/knowledge/` | chunking, parsing, Docling, tagging, embeddings, versions, constraints, coverage, pipeline, GCS emulator, M2 demo |
| `tests/live/` | Vertex contract tests (opt-in) |

## Pre-commit hooks
`.pre-commit-config.yaml` uses local hooks only:
- **no-env-file**: blocks committing `.env`;
- ruff and ruff-format;
- mypy;
- the web lint and typecheck.

## CI (`.github/workflows/ci.yml`)

| Job | Steps |
|-----|-------|
| `backend` | locked install → ruff + format → mypy (`app`, `workers`) → migrations upgrade / full downgrade / upgrade → GCS emulator → pytest with a pgvector Postgres service and `REQUIRE_DB_TESTS=1` |
| `web` | `npm ci` → lint → typecheck → Vitest → build |
| `images` | compose config check → build images → whole stack up (`--wait`) → `demo_m2.py` through the containerised API and worker → logs on failure |

- Actions are pinned to commit SHAs.
- Superseded PR runs are cancelled, but pushes to `main` always run.
- Dependabot runs weekly for actions, uv, npm and Docker, with minor and
  patch updates grouped.

## Configuration
All configuration lives in one repo-root `.env`. See `.env.example`, which
documents every variable. The main groups:

| Group | Variables |
|-------|-----------|
| Runtime | `ENVIRONMENT` (local / test / staging / production), `LOG_LEVEL`, `SENTRY_DSN`, `CORS_ORIGINS` |
| Database | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `APP_DB_PASSWORD`, `DATABASE_URL` (owner: migrations and catalog tests only), `APP_DATABASE_URL` (app_user: everything else) |
| Auth | `AUTH_PROVIDER` (clerk / fake), `CLERK_ISSUER`, `CLERK_AUTHORIZED_PARTIES`, `CLERK_SECRET_KEY` |
| Web | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `NEXT_PUBLIC_AUTH_PROVIDER` |
| Jobs | `CELERY_BROKER_URL`, `CELERY_TASK_ALWAYS_EAGER` |
| Storage and parsing | `STORAGE_PROVIDER` (memory / local / gcs), `STORAGE_LOCAL_DIR`, `GCS_BUCKET`, `STORAGE_EMULATOR_HOST`, `PARSER_PROVIDER`, `MAX_UPLOAD_MB`, `MAX_PAGES`, `PARSE_TIMEOUT_SECONDS`, `OCR_MIN_CONFIDENCE` |
| Vertex AI | `VERTEX_PROJECT`, `GOOGLE_APPLICATION_CREDENTIALS` (or ADC), `EMBEDDINGS_PROVIDER`, `EMBEDDINGS_MODEL`, `EMBEDDINGS_DIMS`, `EMBEDDINGS_LOCATION`, `EMBEDDINGS_CONCURRENCY`, `EMBED_MAX_TOKENS`, `LLM_PROVIDER`, `LLM_SMALL_MODEL`, `LLM_LOCATION`, `LLM_TIMEOUT_SECONDS`, `TAGGING_MAX_SECTIONS` |

Startup guards:
- `AUTH_PROVIDER=fake` is refused outside local/test.
- Clerk outside local/test needs both `CLERK_ISSUER` and `CLERK_AUTHORIZED_PARTIES`.

Rules (CLAUDE.md):
- no secrets in code;
- every new variable goes into `.env.example`;
- never commit `.env`.

## Adding things safely

| You add… | You must also… |
|----------|----------------|
| A `/v1` route | add a case to `CASES` in `tests/tenancy/test_cross_tenant.py` (the build fails otherwise) |
| A tenant table | give it `workspace_id`, ENABLE + FORCE RLS, a policy and explicit grants to `app_user` (the catalog test fails otherwise) |
| A top-level backend package | `COPY` it in `backend/Dockerfile` (`test_dockerfile.py` fails otherwise) |
| An external service | put it behind a provider interface with a fake (ADR-0004) |
| A pipeline step | first write `docs/failure-modes/<component>.md` |
| A significant decision | write a short ADR in `docs/adr/` |
| An env var | add it to `.env.example` |

## Known environment quirks
- In some Codespaces, uv's TLS handshake to PyPI stalls. To cope with this,
  `post-create.sh` and the API Dockerfile fall back to pip, installing the
  same hash-locked set. On GitHub, the normal uv path is used.
- A full `uv sync` downloads torch (CPU build) and Docling, so it's large.
  The first worker run also downloads Docling's models into `HF_HOME`.
