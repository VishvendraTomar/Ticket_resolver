# ADR-0012: A logbook of steps in Postgres, to continue after a failure

- Status: Accepted (owner's go-ahead 2026-12-24)
- Date: 2026-12-24
- Changes: ADR-0007 (leases, retries, crash recovery). Design: [RECOVERY.md](../RECOVERY.md)

## Context
ADR-0007 said a crashed job "continues safely from the last completed step". Breaking it on purpose
showed otherwise: after a crash or one dropped connection while reading a file, the document stayed
"parsing" for good, and embeddings that failed late were all paid for again.

## Decision
- **Two tables.** `runs` (one per document version) and `run_steps` (one row per attempt). A step's
  result and its "done" are saved in one transaction, so they can't disagree.
- **Reuse by fingerprint.** `read` and `split` are reused if their last attempt finished and worked from
  the same input (file, parser version, splitting rules). `tag` ends its job, so it is never reused.
  `embed` saves each batch; the saved vectors are its own bookmark.
- **Short, renewed leases.** Two minutes, renewed every 30 seconds, instead of 20 minutes at once. A dead
  worker is noticed quickly and a slow one isn't mistaken for dead.
- **A check every minute** (Celery beat) queues unfinished versions whose time ran out. It also covers a
  queue that was down or lost its messages. A document is queued at most once per 10 minutes.
- **Three crashes in a row at one step** mark the document failed. Otherwise a file that kills the
  worker would be retried for ever.
- **One lookup across workspaces.** The check needs to find stalled documents anywhere, and `app_user`
  can't. `app_stalled_versions()` runs as the owner and returns two ids per document. All further work
  runs inside that workspace. The owner gets a read policy on `document_versions`, because on Cloud SQL
  it isn't a superuser and RLS applies to it too.

## Alternatives considered
- **Redis, LangGraph checkpoints, Temporal, n8n:** see RECOVERY.md section 2.
- **Rely on Celery redelivery:** the message comes back while the dead worker's lease still counts, is
  skipped and is gone. It also can't help if Redis loses the message.
- **A delayed "check on me" message per job:** no lookup across workspaces, but lost together with Redis.
- **Keep the read file in object storage:** a second place to secure and clean up. It is in the step's row
  instead, only until the tags are suggested.

## Consequences
- The worker must run with `-B`, or beat must run separately. Several may: the work is claimed.
- Whoever changes how text is split must raise `SPLIT_RULES`.
- The live map (RECOVERY.md step 3) can read the same rows.
