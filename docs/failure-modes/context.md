# Failure modes: requester context

Scope: turning what we know about the person asking into a jurisdiction chain,
scope values and an event date (`app/context`). Every value records its source.

The invariant: **we never guess where someone is. Unknown stays unknown, and is
reported.**

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | Country unknown, so the person silently gets the Global policy | No country in the request | Nothing is searched; the result is `needs_context` and names `country` | `test_retrieval.py::test_unknown_country_is_never_global` |
| 2 | A state that isn't in the country ("DE" + "US-CA"), or a code that isn't a country ("EU") | Checked against the jurisdiction tree | 422 | `test_context.py::test_state_must_belong_to_country`, `::test_country_must_be_a_country` |
| 3 | Unknown state or worker type changes the answer, and nobody notices | A second, wider search in which unknown values match anything. If a top result is only reachable with the missing value, that value matters | The missing field is named in `clarify`. The excluded text itself is never returned | `test_retrieval.py::test_missing_state_is_asked_for_when_it_matters`, `::test_unknown_worker_type_is_asked_for` |
| 4 | An unknown scope field or value ("worker_type: freelancer") silently matches nothing | Checked against the workspace's scope fields | 422 | `test_retrieval.py::test_unknown_scope_value_is_rejected` |
| 5 | The event date is missing | — | Today (UTC) is used, and the source says `default` | `test_context.py::test_event_date_defaults_to_today_and_says_so` |
| 6 | A fact is misspelled or misplaced (`date` instead of `event_date`, `worker_type` outside `scope`), is dropped silently, and the answer is for someone else (found through our own tests) | — | Request bodies refuse unknown fields: 422 naming the field | `test_retrieval.py::test_misspelled_facts_are_refused` |

## Not covered yet
- Requester profiles with dated history, and signals that disagree (profile says
  Germany, ticket says France).
- Work location vs contracting entity (two jurisdictions for one person).
- Taking the country or event date from the ticket text.
