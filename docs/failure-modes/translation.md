# Failure modes: searching in the policy's language

Scope: before searching, the small model puts the question into each language of the
policies that apply to this person (`app/retrieval/translate.py`). First part of query
understanding (SPEC §9.1).

Why: keyword search only matches text in the question's own language. Measured on
2026-12-24: for an English question about French leave, vector search ranked the French rule
1st, but keywords only matched an English company page, and fusion put that page on top.

The invariant: **a translation only adds searches inside the hard filter. The question as
asked is always searched by meaning too, and is what the judge reads.**

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | The right policy is in another language and ranks below unrelated text in the question's language | — | Every language of the applicable documents is searched, and all lists are fused | `test_translation.py::test_policy_in_another_language_comes_first` |
| 2 | The model is down or slow | Typed provider errors and a time limit | The search runs with the question as asked; the trace lists the languages it couldn't cover in `untranslated` | `test_translation.py::test_outage_searches_the_question_as_asked`, `::test_slow_model_is_cut_off` |
| 3 | The model skips a language, or returns one we didn't ask for, or an empty or huge text | Its answer is checked against the requested languages | Unusable entries are dropped; the language is listed in `untranslated` | `test_translation.py::test_unusable_translations_are_dropped` |
| 4 | The translation is wrong | Not detected | The original question is still searched, so it can add noise but not hide a result the original finds; the judge reads the original | `test_translation.py::test_wrong_translation_cannot_hide_the_original` |
| 5 | The question tells the model what to do | — | It is sent as labelled data, and the output is only ever used as search text inside the hard filter | `test_translation.py::test_question_is_sent_as_data` |
| 6 | Languages of policies that don't apply to the person leak into the request | — | Languages are read from the filtered set only | `test_translation.py::test_only_languages_of_applicable_policies` |
| 7 | A wording is keyword-searched in documents of another language, where words like "a" and "at" match by accident ("Buchstabe a") and lift unrelated sections. Measured 2026-12-24: it pushed § 3 of the German leave act below § 7 | — | Each wording's keywords are searched only in documents of its own language; meaning is compared with every document. If the question's language is unknown, its keywords go everywhere | `test_translation.py::test_keywords_stay_in_their_own_language`, `::test_which_text_searches_which_language` |

## Not covered yet
- A document marked with the wrong language is searched in that wrong language.
- One extra model call per question. Its latency and cost belong in the M3 ablation report.
- Topic, sub-questions, rewrites and event-date extraction (rest of query understanding).
