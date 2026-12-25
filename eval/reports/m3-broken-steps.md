# What a broken step does to the golden set

Northwind, 65 questions, 2026-12-26. Embeddings `vertex/gemini-embedding-001@768`, translation
`gemini-3.5-flash`, judge `gpt-5.6-luna`. One run each at commit 6b40cb7 (the row without a judge:
just before it); a difference of 1 or 2 questions can be chance. How: `BREAK_FILE`, see
[evaluation.md](../../docs/failure-modes/evaluation.md).

| Broken | As expected | Rules shown | Where rules got lost | Does anyone notice? |
|---|---|---|---|---|
| nothing | 59 of 65 | 50 of 52 | filter 2 | |
| translation down | 60 | 50 | filter 2 | yes, marked `untranslated` |
| translation wrong | 56 | 50 | filter 2 | no |
| search wrong (all vectors equal) | 58 | 50 | filter 2 | **no, and this set doesn't either** |
| no judge | 49 | 50 | filter 2 | yes, marked not judged |
| judge rejects everything | 18 | 0 | filter 2, judge 50 | only this set |

No passage that doesn't apply to the person came back in any run.

**What it means.** The filter leaves 13 passages in the middle case and 18 at most, and the judge reads up
to 50. So the judge sees everything, whatever the search does. This set tests the filter and the
judge. It says **nothing** about the search, the embeddings or the translation; its recall of 96%
must not be used for the M3 gate. That needs a knowledge base where one person has hundreds of passages.
