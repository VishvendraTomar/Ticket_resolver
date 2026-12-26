# Failure modes: retrieval

Scope: finding the policy text that applies to one person on one date
(`app/retrieval`): hard filter in SQL, vector + keyword search, fusion, parent
sections and one cross-reference hop.

The invariant: **text from another country, scope, date or workspace is never
returned, however similar it looks. The filter decides what may be searched;
similarity only orders it.**

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | A similar rule from another country is returned | — | Jurisdiction, scope, status and dates are conditions of every search query, not a later step | `test_retrieval.py::test_only_applicable_chunks_come_back` (compared with an independent check over many requesters) |
| 2 | An outdated or future version is returned | — | `effective_from ≤ event date < effective_to` | `test_retrieval.py::test_event_date_picks_the_version` |
| 3 | A cross-reference leads out of the chain (a Germany section pointing at a Bavaria-only annex) | The target goes through the same filter | The reference is dropped | `test_retrieval.py::test_cross_reference_cannot_leave_the_chain` |
| 4 | Keyword search finds nothing because a question has words the policy doesn't | — | Each rare word may match on its own, in each document's own language | `test_retrieval.py::test_question_words_missing_from_the_policy_do_not_block_keywords` |
| 5 | The person's word isn't the policy's word ("PTO" vs "annual leave") | Glossary | A second query with the glossary's synonyms is fused in | `test_fusion.py::test_glossary_expansion`, `test_retrieval.py::test_glossary_bridges_vocabulary` |
| 6 | Chunks have no vector for the active model (the provider was switched), so vector search quietly returns less | Count of allowed chunks without a vector | Reported in the trace as `chunks_without_embedding`; keyword search still finds rare words, but no longer common ones | `test_retrieval.py::test_missing_embeddings_are_reported` |
| 7 | Another tenant's text is returned | — | RLS plus an explicit workspace condition | `test_cross_tenant.py` (`/retrieve` case) |
| 8 | Nothing applies to this person | Empty allowed set | `no_evidence`; never widened sideways to another country | `test_retrieval.py::test_no_evidence_when_nothing_applies` |
| 9 | Common words ("day", "work") match by accident and push the right rule down. Measured 2026-12-26: 53 of 69 rules in the first 8, 69 without them | Golden set (`--set real`) | Only words in at most 3 passages, or 1% of this person's passages, count (ADR-0015) | `test_retrieval.py::test_only_rare_words_count_as_keywords` |

## Not covered yet
- **"Found something" isn't "found the answer".** Search always returns its best
  matches, even if none answers the question. Judging that needs the reranker
  and a calibrated evidence score (rest of M3). Until then no result here may be
  shown as an answer.
- Vector search is exact over the allowed set, which is right while that set is
  small. HNSW with iterative scan is needed for large workspaces.
- Query rewriting and sub-questions (small model).
- The rare-word query reads all of a person's passages: 0.12 s for 12,000, 0.7 s for 62,000.
- **A question in another language than the policy.** Keyword search can only match text in the
  question's language, so fusion lifted that text above a better vector match. The question is
  now translated first: see translation.md.
