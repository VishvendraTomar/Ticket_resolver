# Failure modes: the logbook (continuing after a failure)

Scope: `runs` and `run_steps`, who may work on a document, and how unfinished work is found again
(`app/runs`, `app/ingestion/pipeline.py`, `workers/`). Documents only; questions come next.
Design: [RECOVERY.md](../RECOVERY.md), ADR-0012.

The invariant: **a document is always finished, being worked on, waiting for a known time, or marked
failed with a reason. It is never silently stuck, and a finished step isn't paid for twice.**

Steps: `read` (file to blocks) → `split` (sections, chunks, references) → `tag` (suggestions) → a
person confirms → `embed`.

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | The worker process is killed in the middle of a step (deploy, out of memory) | It stops renewing its two-minute claim | A check every minute queues the document again. The dead attempt is marked `interrupted` and work continues at that step | `test_crash.py::test_killed_process_continues` (really kills a process), `test_resume.py::test_abandoned_work_is_found_and_queued` |
| 2 | A short outage: the automatic retry skips its own unfinished work, and the document stays "parsing" | — | A retry may take over any unfinished step that nobody holds | `test_resume.py::test_one_dropped_connection_heals_itself` |
| 3 | Continuing repeats finished steps: the file is read again, for minutes, or embeddings are paid for again | Attempts per step in the logbook | The saved blocks are reused, sections aren't rebuilt, and vectors are saved batch by batch | `test_resume.py::test_continues_at_the_step_that_stopped`, `::test_embedding_keeps_finished_batches` |
| 4 | Continuing uses results that no longer fit: a new parser version or new splitting rules | Fingerprint of the step's input | That step and the ones after it run again | `test_resume.py::test_changed_input_runs_the_step_again` |
| 5 | A document that crashes the worker every time is retried for ever and blocks the others | Attempts in a row that ended as `interrupted` | After 3, it is marked failed with a reason. A person can still try again | `test_resume.py::test_a_document_that_keeps_crashing_the_worker_is_stopped` |
| 6 | A slow job loses its claim, another takes over, and both write | Every write checks the claim | The first one's results and errors are thrown away | `test_resume.py::test_a_worker_that_lost_its_claim_changes_nothing` |
| 7 | A long but healthy job is mistaken for a dead one | — | The claim is renewed every 30 seconds while the job runs | `test_resume.py::test_claim_is_renewed_while_working` |
| 8 | The queue is down at upload, or loses its messages: the document waits for ever | No one picked it up within 10 minutes | The upload still succeeds; the check of #1 queues it again | `test_resume.py::test_queue_outage_does_not_fail_the_upload`, `::test_abandoned_work_is_found_and_queued` |
| 9 | The check itself floods the queue, or jumps in while a retry is waiting its turn | Every wait has a "leave alone until" time | It queues a document at most once per 10 minutes, and not before the retry is due | `test_resume.py::test_waiting_work_is_left_alone` |
| 10 | The check must look across workspaces, which could open a hole in tenant isolation | — | One database function returns two ids for stalled documents and nothing else. All work then runs inside that one workspace | `test_catalog.py`, `test_resume.py::test_stalled_lookup_returns_ids_only` |
| 11 | An old message for the first job arrives after the tags were confirmed, and rebuilds the sections without them | Status | Only unfinished first-job states are accepted. `failed` no longer is; a retry changes it first | `test_resume.py::test_old_message_cannot_undo_confirmed_tags` |
| 12 | The "Retry" button refuses a document that is stuck | — | Retry works for failed documents and for unfinished ones that nobody is working on | `test_resume.py::test_retry_button_works_on_stuck_documents` |
| 13 | One workspace reads another's steps | RLS | 404 | `test_cross_tenant.py` |

## Not covered yet
- The fingerprint doesn't notice a change in our own splitting code. Whoever changes it must raise
  `SPLIT_RULES`.
- Tag suggestions are saved per document, not per batch: a crash there repeats the whole step.
- When the check can't run (no worker at all), nothing resumes by itself. The button still works.
- Nobody is told about failed documents; they have to look. Alarms: M6.
