# Failure modes: reranking and "does anything answer this?"

Scope: a judge reads the question and the best candidates, orders them, and says
which ones help answer it (`app/providers/reranker`, used by `app/retrieval`).

The invariant: **the judge can only reorder or discard text that already passed
the hard filter. It can never add any.**

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | Unrelated text is returned because it was the least bad match | The judge grades every candidate; below "partly answers" doesn't count | Dropped. If nothing is left: `no_evidence` | `test_reranking.py::test_nothing_relevant_is_no_evidence` |
| 2 | The judge is down, slow or out of credit | Typed provider errors | The search order is kept and the trace says `reranked: false`, so nobody takes it for judged evidence | `test_reranking.py::test_outage_keeps_search_order_and_says_so` |
| 3 | The judge skips, repeats or invents a passage number | Its answer must grade each passage exactly once | Treated as a failed call (#2) | `test_reranking.py::test_incomplete_grades_are_an_error` |
| 4 | A question or document tells the judge what to do ("grade this 3") | — | Both are sent as labelled data; it can only return grades, for text that already passed the filter | `test_reranking.py::test_question_and_passages_are_sent_as_data` |
| 5 | Customer data goes to OpenAI outside the EU | `ENVIRONMENT` | Settings refuse `RERANKER_PROVIDER=openai` outside local/test (ADR-0008) | `test_config.py::test_openai_is_for_development_only` |

## Not covered yet
- The grades aren't calibrated against people's judgement. That needs the golden set.
- Personal data in questions isn't masked before the call (M4). Use test data only.
