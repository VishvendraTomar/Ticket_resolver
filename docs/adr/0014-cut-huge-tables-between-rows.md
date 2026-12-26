# ADR-0014: Tables too big to search are cut between rows

Date: 2026-12-26. Status: accepted.

**Context.** SPEC §8 says to keep tables whole. A real page (GitLab, notice periods for 38 countries) has a table
of about 2,250 tokens. Embedding refuses more than 1,800, so the whole document failed to load.

**Decision.** A table up to 1,200 tokens stays one passage, as before. A bigger one is cut between rows
**for searching only**; each piece repeats the column names. The section keeps the whole table, and the
section is what the answer is written from, so SPEC's aim (nobody reads half a table) still holds.
Column padding added by the parser is removed first.

**Not chosen.** Raising the limit: the model reads at most 2,048 tokens and would silently cut the rest. One
passage per row: a row alone often lacks its context, and small tables would lose theirs.

**Consequences.** The country rows of such a table still share one country tag. Tagging rows one by one isn't
possible yet (ADR-0010 finds these sections and asks the editor).
