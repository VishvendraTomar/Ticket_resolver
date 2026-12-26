# ADR-0015: Word search only looks for rare words

Date: 2026-12-26. Status: accepted.

**Context.** Search by meaning and search by words were merged as equals. On the large test set the words pushed the
right rule down: "day" and "work" match nearly everywhere, and in rank fusion such a match counts as much as one by
meaning. But search by meaning alone missed two codes ("EDD", "ISOS").

**Decision.** Word search only uses the question's rare words: those in at most 3 passages, or 1% of the passages
this person may see. Passages are ordered by how rare their words are. SPEC §9.3 (meaning + words) still holds.

| No translation, no judge, 69 questions with a known rule | Rule in the first 8 | Mean reciprocal rank |
|---|---|---|
| meaning + all words (before) | 53 | 0.59 |
| meaning only | 67 | 0.84 |
| **meaning + rare words** | **69** | 0.70 |

**Not chosen.** Meaning only: simpler and puts the rule 1st more often, but misses codes. The judge reads up to 50
passages and repairs the order; it can't repair a passage that is missing. A smaller weight for word search: one more
number to tune, and accidental matches stay.

**Consequences.**
- 3 and 1% were chosen before measuring and not tuned. They were measured on our own questions only.
- 67 against 69 is two questions. The clear result is 53 against 69.
- The rule is less often 1st (0.70 against 0.84), so without a judge the order is worse than by meaning alone.
- In a small knowledge base nearly every word is rare, so little changes there.
- If passages have no vector, word search alone now finds less. The trace already reports such passages.
- Time for the query: 0.01 s for 477 passages, 0.12 s for 12,000, 0.7 s for 62,000. Look again above about 12,000 per person.
