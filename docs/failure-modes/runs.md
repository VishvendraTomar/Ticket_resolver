# Failure modes: the logbook (continuing after a failure)

Scope: `runs` and `run_steps`, who may work on a document, and how unfinished work is found again
(`app/runs`, `app/ingestion/pipeline.py`, `app/questions`, `workers/`).
Design: [RECOVERY.md](../RECOVERY.md), ADR-0012.

The invariant: **a document is always finished, being worked on, waiting for a known time, or marked
failed with a reason. It is never silently stuck, and a finished step isn't paid for twice.**

## Documents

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

## Questions

Steps: `filter` (what applies to this person, on this date) → `translate` → `search` → `judge` →
`decide` (what is returned, and why).

The invariant: **a question that was accepted is never lost, "we couldn't look" is never reported as
"no policy covers this", and continuing never answers from rules that changed in the meantime.**

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 14 | A service is down: the person gets a bare 500 and the question is gone | Typed errors | It is saved as `paused`. The answer is 503 `paused` with its id: an error on purpose, so no caller mistakes it for "nothing found" | `test_questions.py::test_outage_pauses_the_question` |
| 15 | Continuing repeats finished steps (translation, judge) | Attempts in the logbook | Saved results are reused | `test_questions.py::test_continues_at_the_step_that_stopped` |
| 16 | A policy is published, ended or withdrawn during the pause, and the old result is used | The filter step runs again on every continue. Its fingerprint covers every passage that could matter to this person, the overrides, the glossary and the person's facts | Changed: search and judge again. Unchanged, or changed for another country only: keep them | `test_questions.py::test_changed_policy_is_searched_again`, `::test_change_elsewhere_keeps_the_result` |
| 17 | Continued the next day, "today" is another day and another rule applies | — | The day it was asked is stored and used | `test_questions.py::test_today_is_the_day_it_was_asked` |
| 18 | "Continue" is pressed twice, or while the automatic check is at it | A claim on the question | The second gets 409; a finished question returns its stored result | `test_questions.py::test_continue_twice_at_once`, `::test_continuing_a_finished_question_returns_it` |
| 19 | The API process dies halfway: no answer, no id | Its two-minute claim runs out | The check every minute continues it | `test_questions.py::test_abandoned_question_is_continued` |
| 20 | A service stays down and questions are retried for ever | Tries | 6 tries with longer waits (about half an hour), then `failed` with a reason. A person can still continue it | `test_questions.py::test_gives_up_after_enough_tries` |
| 21 | A slow provider keeps the person waiting | 20-second limit on making the question's vectors | Paused (#14) | `test_questions.py::test_slow_embeddings_pause` |
| 22 | Translation or judge was down, and its poor result is reused when continuing | Those attempts are `degraded` | Only `done` results are reused, so they are tried again | `test_questions.py::test_degraded_steps_are_tried_again` |
| 23 | Looking up a finished question later shows other text than the person saw | — | The result keeps passage ids. Published text never changes, and withdrawn text can still be read this way | `test_questions.py::test_finished_question_shows_what_was_found` |
| 24 | Questions hold personal data and pile up | Days since it was finished | After `QUESTION_RETENTION_DAYS` (365) the question, the person's facts and the results are removed; status, counts and times stay | `test_questions.py::test_old_questions_are_forgotten` |
| 25 | Error messages or counts in the logbook repeat the question's text | — | Summaries hold counts and names only | `test_questions.py::test_logbook_summaries_hold_no_question_text` |
| 26 | One workspace reads or continues another's questions | RLS | 404 | `test_cross_tenant.py` |
| 27 | Someone in the same company reads a colleague's private question | Role, and who asked | Only whoever asked, agents, admins and owners see it; for the others it doesn't exist (404) | `test_questions.py::test_questions_are_private` |
| 28 | An unresolved question is deleted because it is old | Status | Only finished ones are ever cleaned up. A database rule refuses the rest | `test_questions.py::test_unresolved_questions_are_never_forgotten` |

## Not covered yet
- Someone who gets "paused" and asks again creates a second question; both are worked on. Duplicates are
  recognised when tickets arrive (M7a).
- A question continued automatically has nobody waiting for it. Its result can be read, and M4 will
  put it in front of an agent.
- Personal data isn't masked before it is stored or sent to a model (M4). Use test data only.
- Deleting one person's questions on request: M6.
- The fingerprint doesn't notice a change in our own splitting code. Whoever changes it must raise
  `SPLIT_RULES`.
- Tag suggestions are saved per document, not per batch: a crash there repeats the whole step.
- When the check can't run (no worker at all), nothing resumes by itself. The button still works.
- Nobody is told about failed documents; they have to look. Alarms: M6.
