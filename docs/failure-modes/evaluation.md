# Failure modes: the golden set and the break switches

Scope: `eval/golden`, `eval/run_golden.py`, `app/evaluation`, `app/providers/breaker.py`.
Design: [RECOVERY.md](../RECOVERY.md) sections 5 and 7.

The invariant: **a number in a report means what it says, and can be produced again.**

## Golden set: about 60 questions with known right results

Each question says who asks, what must come back (a sentence in a policy), or that nothing should,
or what we must ask first. A rule is followed through: written → applies → in force → found → kept
by the judge → shown. The first stage without it is the one to fix.

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | The right document counts as a hit although the paragraph is wrong | — | The label is a sentence, not a document | `test_golden.py::test_every_rule_is_in_its_document`, `test_journey.py` |
| 2 | A label is wrong or a policy file was edited: a good system scores badly | Every quoted sentence is looked up in its file | The test fails and names the case | `test_golden.py::test_every_rule_is_in_its_document` |
| 3 | Always returning something looks good | — | Cases where the right result is nothing, or a question back; reported per kind, never only as one total | `test_golden.py::test_covers_the_hard_kinds` |
| 4 | One total hides a rule from the wrong country | Every returned passage is checked against the person's places, date and scope, with code that doesn't use the filter | Counted apart. Must be 0, whatever the models are | `test_golden_run.py` |
| 5 | The blame goes to the wrong step | — | The stages are read from what the run saved, not from a second run that may differ | `test_journey.py` (one test per stage) |
| 6 | Expected results are changed until the score looks good | Git history of the file | A label changes only when the policy text proves it wrong; the reason goes into LEARNINGS.md. Known misses stay in | review |
| 7 | "Today" moves, and answers change by themselves | — | Every case has a date; without one of its own it uses 2026-12-01 | `test_golden.py::test_every_case_has_a_date` |
| 8 | Nobody knows what produced a number | — | The report names models, golden set fingerprint and commit | `test_golden_run.py` |
| 9 | A model was down during the run, and its misses count as bad quality | `reranked`, `untranslated`, failed requests | Counted in the report: such a run says nothing about quality | `test_golden_run.py::test_report_says_when_a_service_was_down` |
| 15 | The set is too easy for a step, so a good score proves nothing about it | Run it with that step on `nonsense`: the score must fall. The report shows how many passages there are to choose from | Known for Northwind: at most 18, all read by the judge. It tests the filter and the judge, **not** the search or the translation. The large set (`--set real`) tests the search | by hand, eval/reports/m3-broken-steps.md |
| 16 | Repeated runs with real models use up the budget unnoticed (this happened) | Number of new paid calls, printed after every run | Answers are saved in `data/eval` and reused. A new call needs `--paid` | `test_saved_answers.py` |
| 17 | Pages on the internet change, and the quoted sentence is gone | Stage `not written` | The downloaded files are kept. `not written` in the report means: check the label, not the search | report |

## Break switches

`BREAK_FILE` names a file with lines like `search=down`. It is read at every call, so removing a
line repairs the step while everything keeps running.

| Mode | Meaning |
|---|---|
| `down` | The service refuses, as in an outage |
| `slow` | It answers after a minute |
| `crash` | Our process dies on the spot |
| `nonsense` | A well-formed answer that is wrong. No step reports an error |

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 10 | A switch is left on where customers are | `ENVIRONMENT` | The app refuses to start with `BREAK_FILE` outside local and test | `test_breaker.py::test_refused_outside_local_and_test` |
| 11 | A typing mistake breaks nothing, and we believe the step survived | Unknown step or mode | An error, not silence | `test_breaker.py::test_typing_mistakes_are_errors` |
| 12 | The switch tests other code than the one used for real | — | It sits around the outside service only, inside our retries and checks | `test_breaker.py` |
| 13 | A step can't be continued after breaking | Compared with an unbroken run | Same result, and finished steps didn't run again | `test_break_steps.py` |
| 14 | `nonsense` can't be noticed by any step | — | The golden set notices: its score falls. In real use only people can (M4 handoff, M6 trends) | `test_golden_run.py::test_nonsense_shows_up_as_lost_rules` |

## Not covered yet
- Two policies that disagree: Northwind has none on purpose. Needed before M4's gate.
- The large set has about 370 passages per person. A real company has thousands.
- The cases were written by the same author as the system. Cases from real handoffs replace this
  weakness later.
- Written answers: M4 and M5.
