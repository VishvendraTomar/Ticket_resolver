# Which kind of search finds the rule? (large knowledge base)

2026-12-26. 15 real public pages, 477 passages; one person has about 374 to choose from (Northwind: 13).
47 questions with a known rule, 6 without. Embeddings `vertex/gemini-embedding-001@768`, translation
`gemini-3.5-flash`, **no judge**. One run each. Set: `eval/golden/real-v0.jsonl`.

| Search | Rule in the first 8 | Rule found at all¹ | Mean reciprocal rank | Seconds, middle |
|---|---|---|---|---|
| **meaning only, not translated** | **47 of 47** | 47 | **0.87** | **2.4** |
| meaning only, translated | 47 | 47 | 0.86 | 4.2 |
| meaning + words, translated (what we did then) | 41 | 47 | 0.60 | 4.1 |
| meaning + words, not translated | 31 | 47 | 0.42 | 1.8 |
| words only, translated | 24 | 37 | 0.29 | 4.1 |
| meaning broken on purpose + words | 15 | 27 | 0.10 | 2.2 |

¹ Among the passages good enough to be judged (50).

- **This set can fail**: with a broken search it falls from 41 to 15. Northwind stayed at 58 of 65.
- **Word search makes the results worse here.** It counts as much as the search by meaning, and its matches are
  often accidental ("day", "work").
- **Translation mostly repairs the damage done by word search.** Search by meaning doesn't need it.

**Don't conclude too much.**
- The questions deliberately avoid the policy's own words. That is how people ask, but it is unfair to word search.
  Names and codes ("COBRA", "form P45", "§ 7") are missing, and that is where word search should win.
- 47 questions, one author, one run each. A difference of 1 or 2 is chance; 41 to 47 and 0.60 to 0.87 probably isn't.
- The runs with a judge were stopped to save money, so the effect after the judge isn't known. The judge can
  repair the order, because all 47 rules reach it.

## Second round: names and codes (same day)

22 questions with names and codes added ("COBRA", "§ 13 BUrlG", "ISOS app"), 69 with a known rule. **Not translated**,
no judge. New search: words only count if they are rare (ADR-0015).

| Search | Rule in the first 8 | Avoids the policy's words (33) | Other language (14) | Names and codes (22) | Mean reciprocal rank |
|---|---|---|---|---|---|
| meaning + all words | 53 of 69 | 27 | 4 | 22 | 0.59 |
| meaning only | 67 | 33 | 14 | 20 | 0.84 |
| **meaning + rare words (now)** | **69** | 33 | 14 | 22 | 0.70 |
| rare words only | 24 | 6 | 0 | 18 | 0.31 |

- Search by meaning found 20 of 22 names and codes, more than expected. It missed "EDD" and "ISOS".
- A full score means this set can no longer show an improvement here. The next one needs harder questions.
- Translation with the new search was not measured: 69 of 69 without it leaves nothing to gain on this set.
- Cost: 90 embedding calls, no Gemini Flash, no judge.
