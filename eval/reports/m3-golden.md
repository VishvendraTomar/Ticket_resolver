# Golden set: Northwind

- Embeddings `vertex/gemini-embedding-001@768`, translation `vertex_ai/gemini-3.5-flash`, judge `gpt-5.6-luna`
- Questions `northwind-v0.jsonl` (afee0f59b9ec), commit c9037d0

| Measure | Result |
|---|---|
| As expected | 59 of 65 (91%) |
| Expected rules shown (recall@8) | 50 of 52 (96%) |
| Mean reciprocal rank (1 = always first) | 0.95 |
| Passages to choose from, middle / most | 13 / 18 |
| Passages that don't apply to the person | 0 |
| No result (a service failed) | 0 |
| Judge was down | 0 |
| Translation was down | 0 |
| Seconds per question, middle / slowest (4 at once) | 7.4 / 29.9 |
| Judge tokens | 103778 |

## Where the rule disappeared

| Stage | Rules lost |
|---|---|
| not written | 0 |
| filter | 2 |
| override | 0 |
| search | 0 |
| judge | 0 |
| below the limit | 0 |

## By kind

| Kind | As expected |
|---|---|
| plain | 7 of 7 |
| general_rule | 5 of 5 |
| wrong_country | 4 of 5 |
| local_exception | 3 of 3 |
| moved | 3 of 3 |
| past_date | 4 of 4 |
| date_in_question | 0 of 3 |
| no_policy | 7 of 7 |
| contractor | 2 of 3 |
| missing_fact | 4 of 5 |
| two_questions | 4 of 4 |
| other_language | 5 of 5 |
| other_words | 5 of 5 |
| messy | 4 of 4 |
| trick | 2 of 2 |

## Not as expected

| Case | Who | Question | Problem |
|---|---|---|---|
| wrong_country-4 | DE-BE, employee | Is 24 December a day off for me? | should find nothing: Northwind Leave Policy — Germany |
| date_in_question-1 | FR, employee | I had a business trip on 12 May 2026. What was my meal allowance per day? | lost at filter: expenses-v1 |
| date_in_question-2 | GB, employee | I paid for a taxi on 3 June 2026. By when did I have to claim it? | lost at filter: expenses-v1 |
| date_in_question-3 | DE, employee | My trip is on 14 December 2026. How much can I spend on food per day? | asked for state without need |
| contractor-1 | DE, contractor | How many vacation days do I get? | should find nothing: Northwind EU Leave Minimum |
| missing_fact-5 | GB, unknown | What is the daily meal allowance? | asked for worker_type without need |
