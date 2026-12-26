# Failure modes: the live map

A screen over the logbook (`app/runs/overview.py`, `web/src/app/w/[workspaceId]/map`). It changes nothing,
so its failures are about **telling the owner something that isn't true**.

| # | How it fails | How we detect it | What it does instead | Test that proves it |
|---|--------------|------------------|----------------------|---------------------|
| 1 | A dead worker's step is shown as running for ever | The claim ran out | Shown as interrupted | `test_map.py::test_dead_work_is_not_shown_as_running` |
| 2 | A step that failed and then worked is still counted as failed | Attempts | Only the last attempt at each step counts | `test_map.py::test_only_the_last_attempt_counts` |
| 3 | The counts per cut don't match what the search really used | — | The last cut is compared with the filter's own count | `test_map.py::test_cuts_end_at_what_the_filter_allows` |
| 4 | The map shows a colleague's private question | Role, who asked | The map has counts only. The list and the details come from `/questions`, which checks | `test_map.py::test_map_holds_no_question_text` |
| 5 | It counts another workspace's work | RLS | 404 | `test_cross_tenant.py` |
| 6 | A skipped step (no judge set up) looks like one that hasn't run yet | The question is finished | Shown as skipped, with the reason | `map.test.ts` |
| 7 | Colour is the only sign of a failure | — | Every box has a word and an icon | `map.test.ts` |
| 8 | The connection drops and old numbers look live | The last request failed | A notice says the picture is old | tried in the browser |

## Not covered yet
- Counts cover the last 24 hours. Trends and alarms: M6.
- Costs are shown as tokens, not money.
