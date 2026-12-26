# Learnings

What we tried, what broke, and what we would tell the next project. Newest entries go at the end
of the log. Numbers come from small tests, and each entry says how small.

**Entry format:** problem → what we assumed → options → what we chose and why → what testing
showed → lesson.

## The five questions we ask at every step
1. What is the worst wrong answer?
2. What are we assuming about the data?
3. How would we notice if this step failed?
4. What is the simplest option that could work?
5. Which test would prove us wrong?

## Why the system looks like this
The usual RAG question is "which text is most similar?". Ours is "which text applies to this
person, and which of that answers the question?". Leave rules for Germany and France are nearly
identical as text, so similarity can't separate them.

| Choice | Instead of | Why | Known weakness |
|---|---|---|---|
| Split by heading and clause | Fixed-size pieces | A rule and its exception stay together | One section can cover many countries |
| Header on every chunk (title, place, dates) | Plain text | "Staff receive 30 days" doesn't say who | A wrong tag makes a wrong header |
| Filter, then search | Search, then filter | Other countries' text can't fill the results | A wrong tag hides a policy silently |
| Meaning search + word search | Only one of them | "Vacation" vs "annual leave", and exact terms such as "SSP" | Word search is misled by common words |
| Merge by rank (RRF) | Adding scores | The two scores have different scales | Ignores how strong a match is |
| Postgres for everything | A separate vector database | One place to secure and keep in sync | May slow down at large scale |
| Exact vector search | HNSW index | Misses nothing; the filtered set is small | Slows down as that set grows |
| Fixed steps | An agent | Predictable, testable, auditable | Multi-part questions |

## Log

### 1. Tidy demo files hid the real problems (2026-12-23)
- **Assumed:** documents look like our Northwind samples.
- **Testing showed:** real pages brought their menus along as policy (about 106,000 characters on
  one GitLab page), links cut sentences in half, and accented files were refused at random because
  a check cut a character in two.
- **Chose:** strip page navigation, join linked sentences, decode in steps.
- **Lesson:** test with messy, real documents in the first week.

### 2. Search always returns something (2026-12-24)
- **Problem:** "How much sick pay do I get?" in France has no policy, yet the EU leave rule came back.
- **Assumed:** better embeddings would fix it. They didn't: real ones still missed all 3 questions
  that have no answer.
- **Chose:** a judge that grades whether text helps to answer. A fixed similarity cut-off was
  rejected, because no score means "relevant" across questions and languages.
- **Testing showed:** 9 → 11 of 12 questions. It takes about 10 s per question on real policies.
- **Lesson:** "most similar" isn't "relevant".

### 3. Real embeddings didn't fix cross-language questions (2026-12-24)
- **Problem:** an English question about French leave returned an English company page.
- **Assumed:** a multilingual model solves it.
- **Testing showed:** measured one step at a time, the vector search was right (French rule 1st).
  Word search matched only English text, and merging pushed the French rule down.
- **Chose:** translate the question into the languages of the policies that apply (about 2 s).
- **Lesson:** measure each step on its own, or you blame the wrong one.

### 4. The first translation fix broke something else (2026-12-24)
- **Testing showed:** the cross-language questions were fixed, but a German question that used to
  work lost its top answer. The English wording was matched against German text, where "a" and
  "at" match by accident.
- **Chose:** each wording's words are searched only in documents of its own language.
- **Lesson:** after every fix, re-run what already worked.

### 5. Overrides: one document isn't one topic (2026-12-24, ADR-0009)
- **Problem:** a German leave policy hid the Global bereavement rule. A new German version forgot
  that it replaces the Global one, so both rules came back.
- **Assumed:** a document covers one topic, and editors remember to repeat a setting.
- **Options:** most specific wins; links between clauses; by topic; ask the judge. See the ADR.
- **Chose:** by topic, carried to new versions, with the judge as a safety net.
- **Testing showed, step by step:**
  1. Reading the topic list showed that topics alone fail: bereavement isn't one of the 10
     defaults, so it inherits "leave". That is why the safety net exists.
  2. The first net fired only if nothing in force helped. The real judge caught bereavement and
     moving house 6 of 6 times, but missed "Can I carry unused leave into next year?": it graded
     the German text 2 of 3, which counted as an answer.
  3. The second version compares: flagged when a replaced rule fits better than every rule in
     force. All 4 trap questions were flagged in 2 runs each. No false alarm on 3 normal questions
     (2 runs) or the 12 Northwind questions.
  4. The judge graded the same text differently between runs. The comparison caught both cases.
- **Not proven:** 4 traps that we wrote ourselves are few. They go into the golden set.
- **Lessons:** we had written both gaps down as "not covered yet" and built translation first. Order
  known gaps by the harm of the wrong answer, not by how interesting they are. A fake judge proves
  the wiring; only the real one showed that the rule was too strict.

### 6. The filter was strict, and France still saw Germany's row (2026-12-24, ADR-0010)
- **Problem:** a Global notice table with a row per country showed France the German row.
- **Assumed:** a strict SQL filter keeps other countries out. It does, but it checks the **label on
  the chunk**, not the words inside. The table is one chunk, labelled Global, so it passes for
  everyone. It is like checking the label on a suitcase without opening it.
- **Options:** AI splits it; AI finds it; split every table; filter rows when answering; warn only;
  find it with rules and let a person split it.
- **Chose:** rules find it, publishing stops, a person splits it.
- **Why AI must not split:** if it puts the French row under Germany, the text carries a wrong label
  that looks right. The filter, the search and the judge all trust that label, so nothing after it
  can catch the mistake. AI and rules may *suggest*; whatever decides who sees a rule needs a person.
- **Testing showed, step by step:**
  1. Searching for any country name flags too much: "the consultant is based in the Netherlands"
     isn't a rule for the Netherlands. We look only at names used as labels.
  2. We wrote the rules on 1 handbook page and tried them on 7 others: 43 of 241 sections flagged,
     1 clearly wrong, 3 missed ("Non-US team members", "US-based", "Australia based"). We read the
     flagged and borderline sections, not all 241. Those 3 forms are now covered, so these pages no
     longer count as unseen.
  3. On the five web pages of real policies: 4 flags, all in GitLab's worldwide page, none on the
     British, French or Californian pages.
  4. All tests passed, and then using the screen showed a false alarm: "Austria, Italy" was split
     into both countries, and each part still warned about the other. Fixed.
- **Lessons:** a filter is only as good as the labels it reads. Too many false alarms are a failure
  too, because people stop reading them. Use the feature yourself; tests check only what you
  thought of.

### 7. "Latest" is the wrong goal: we need the rule for that day (2026-12-25, ADR-0011)
- **Problem:** retiring a policy hid it from questions about the time when it applied.
- **Assumed:** a policy is either in use or not. In fact there are three cases: the rule changed, the
  rule ended, or it should never have been published.
- **Options for old chunks:** delete them; overwrite them; rank new ones higher; keep them and filter
  by date.
- **Chose:** keep and filter. Old text costs a little storage, never reaches the search for today,
  and lets us answer about March in August. "Withdraw" exists for mistakes only.
- **Testing showed, step by step:**
  1. Reading the code before building: publishing version 2 ends version 1. Withdrawing version 2
     left version 1 ended, so nobody had a rule. We now store which version closed which.
  2. The coverage map counted ended policies, so a gap looked covered.
  3. "Valid until" on the form meant "first day without it". Someone typing 31 December lost that
     day. Same number, two meanings.
  4. Our own tests sent `date` instead of `event_date`. The API ignored it and answered for today.
     A misplaced `worker_type` was ignored too. Unknown fields are now refused.
- **Lessons:** undo is a feature with its own failures: ask what the first action changed elsewhere.
  Silence is the worst error message. A failing test can be wrong and still find a real problem.

### 8. "Safe to run again" isn't "continues where it stopped" (2026-12-24, design in RECOVERY.md)
- **Problem:** the owner asked how we avoid starting again from step 1 after a failure.
- **Assumed:** our document jobs already handled it: locks, retries, a failure list, a retry button,
  and tests for each.
- **Testing showed:** we killed or disconnected each step. After one dropped connection while reading
  a file, the document stays "parsing" for good: the retry skips itself, no error is recorded, and the
  retry button refuses. Embeddings that fail after 128 of 200 texts keep none of them. Questions
  aren't stored at all.
- **Why the tests missed it:** they set the status back to `queued` by hand before running the job
  again. A real crash leaves `parsing`. The test simulated a kinder failure than the real one.
- **Options:** Redis, LangGraph checkpoints, Temporal, n8n, our own tables. Compared in
  [RECOVERY.md](RECOVERY.md).
- **Chose:** a logbook row per step in Postgres (ADR-0012), documents first.
- **Testing showed, step by step:**
  1. We killed a real worker after 128 of 300 chunks. The next one made only the other 172, and
     nobody pressed anything.
  2. Fixing "retry" alone would have added a new failure: a file that crashes the worker would be
     retried for ever. After 3 crashes in a row it now stops, with a reason.
  3. All tests passed at the first run, so we put nine bugs back, one at a time. Each was caught.
  4. Only the screen showed that a dead attempt was still called "Running" after pressing
     "Continue".
- **Lesson:** to test a crash, crash it. Don't write by hand the state you think a crash leaves.

### 9. Continuing a question: when is a saved result still true? (2026-12-25, ADR-0013)
- **Problem:** an outage halfway gave a bare error and lost the question.
- **Options for "has the knowledge changed?":** a time limit (wrong both ways); a counter raised by every
  publish, end, withdraw and tag change (our own design); a hash of the passages that apply to this person.
- **Chose:** the hash. A counter is wrong the day someone adds a new kind of change and forgets it. It
  also throws away a German result because of a French policy. Running the filter again costs milliseconds.
- **Chose:** an outage is an error (503), not a result with an empty list. "We couldn't look" and
  "no policy covers this" must never look the same.
- **Testing showed:**
  1. We put ten bugs back; nine were caught. The tenth removed end dates from the hash and nothing
     failed. The date was useless there: if the rule still applies, the same passages are found. We
     deleted the code instead of writing a test for it.
  2. Our own error messages were missing in the tests: running migrations switched off the app's loggers.
     A plain SQL mistake took four steps to find.
  3. No test noticed that in Docker the judge was never switched on: `compose.yaml` didn't pass its
     settings on. Now the worker also answers questions, so the same question could get two different
     answers. Both containers now share one block, and a test compares them.
- **Lesson:** a bug you put back that no test notices means a missing test *or* useless code. And once two
  programs do the same work, their settings must come from one place.

### 10. Who may see a question, and when may it go? (2026-12-25, ADR-0013)
- **The owner asked** three things we had answered too quickly: what if someone complains after the text
  is deleted, why may every colleague read a question, and should the system read the company's
  policy before it deletes something?
- **We had it wrong:** old *unfinished* questions were closed and emptied, and every member could
  read everyone's questions. Our tests passed, because they checked what we had decided.
- **Chose:** unresolved questions are never deleted, and the database refuses it too. Only whoever
  asked and the people who handle questions can see one. The period is a setting an admin types in, not
  something a model reads from a document: a wrong answer can be corrected, a wrong deletion can't.
- **Found while fixing:** the period counted from when a question was asked. A question stuck for a
  year would have been emptied within an hour of being answered. It counts from the end now.
- **Lesson:** tests prove that we built what we decided, not that we decided well. Explaining a rule in
  plain words to someone who will live with it is a different test.

### 11. A map of what the system really does (2026-12-25, failure-modes/map.md)
- **Problem:** the owner wants to see, like in n8n, what happens to a document or a question.
- **Options:** n8n itself (it would have to *run* the steps, and leases, tenant isolation and "continue"
  would move there); Langfuse (good for developers, shows model calls, not "which country was cut");
  our own screen over the logbook.
- **Chose:** our own screen with React Flow. The data was already saved for continuing after failures, so the map
  needed one new query (counts per step) and one more number per cut. It polls every 2 seconds;
  a push connection would be faster and is one more thing that can break.
- **Looking at it showed what tests didn't:**
  1. The lines between the boxes vanished when a run was selected. 36 tests were green.
  2. "These policies apply (worker type)" was the answer to a question where the German rule had been
     *cut*, because the worker type wasn't given. Correct data, dangerous words. It now warns.
  3. In one run, search found 17 passages and the judge kept 0. One look says which step to fix. (That
     judge was a stand-in for testing.)
- **Lesson:** save what each step decided, not only its result. Recovery, the map and later the numbers
  about handoffs all read the same rows.

### 12. Breaking the search, and the score didn't move (2026-12-26, failure-modes/evaluation.md)
- **Problem:** twelve questions can't prove a choice, and one score doesn't say *which step* to fix.
- **Options for a "right result":** the right document (easy to label, but the wrong paragraph passes); a model
  that grades the answers (there are no answers yet, and it can be wrong itself); one sentence per rule.
- **Chose:** the sentence. Each of 65 questions names it, or says that nothing covers this, or what we must ask
  first. The rule is followed through every step; the first step without it is the one to fix. It uses
  what the run saved, so later it works for a real handoff too.
- **Chose:** expected results were written before the first run and weren't changed afterwards.
- **Testing showed:**
  1. 59 of 65 with real models. Nothing ever came back that doesn't apply to the person.
  2. **We gave the search random answers, and the score was 58.** 13 passages are left after the filter in the
     middle case, 18 at most, and the judge reads up to 50. The judge hid the broken search. This set
     tests the filter and the judge, not the search. Without breaking it we would have reported
     "96% recall" and passed the milestone.
  3. A judge that rejects everything leaves 18 of 65. Every step reports success meanwhile.
  4. Only the switch `slow` showed that the judge had no time limit of ours. It has one now (30 seconds).
  5. "The judge was missing 3 times" in our first report was wrong: those questions had nothing to
     judge. A report needs tests too.
  6. In one run translation failed for 39 questions, while Google was slow. The report said so, the score was
     the same, and we repeated it.
- **The 6 misses:** the date is only in the text (2); we ask for the state or worker type although it doesn't
  matter (2); the EU leave minimum is tagged for everyone, so a contractor sees it (1); someone asks
  about another country's rule and gets their own (1, arguably fine).
- **Lesson:** before you trust a test set, break the thing it should measure. If the score stays, it
  doesn't measure it.

### 13. A test that can fail, and what it says about our search (2026-12-26, [comparison](../eval/reports/real-search-comparison.md))
- **Problem:** Northwind can't judge the search (step 12). We need hundreds of passages per person.
- **Options:** invented filler (might answer a question by accident, and is easier to tell apart than real
  text); more real policies.
- **Chose:** 15 real pages. Passages were drawn at random and a question was written for each, in an
  employee's words. Choosing passages ourselves would favour the ones we expect to find.
- **Testing showed:**
  1. One real page couldn't be loaded: a table of 38 countries was too long to embed. Half of its size was
     padding. Fixed (ADR-0014).
  2. Broken search now drops from 41 to 15 of 47. This set can fail, so it can be believed.
  3. **Search by meaning alone finds 47 of 47. Together with word search, as we do it today, 41.** The
     translation we added in step 4 mostly repairs what word search breaks.
- **Not changed yet:** the questions avoid the policy's words, which is unfair to word search. First add questions with
  names and codes, then decide: drop word search, or let it count less.
- **GitHub's check failed, ours passed:** a login test built "valid in 2 minutes" when the test run *started*. The suite
  now takes longer than that. We run it in four parts and never noticed. The login code was right.
- **Money:** testing with real models used up half of the monthly cap. Answers are now saved and reused, and new calls
  need `--paid`. We should have done that before the first run, not after.
- **Lesson:** two good ideas (word search, translation) can each look useful only because of the other. Measure
  each alone.

### 14. Word search: keep the rare words, drop the rest (2026-12-26, ADR-0015)
- **Question:** is word search worth keeping? We wrote 22 questions with names and codes, where it should win.
- **Result (69 questions):** all words 53, meaning only 67, meaning + rare words 69. Now built.
- **Why it works:** "COBRA" is in one passage and says everything. "Days" is everywhere and says nothing.
- **Surprise:** search by meaning handles most codes alone. We expected it to fail there.
- **Price:** the right rule is 1st less often than by meaning alone. The judge can repair order, not absence.
- **Test we didn't run:** translation with the new search. Without it we are already at 69 of 69, so paying for the
  answer would have changed nothing.
- **Lesson:** decide what a result would change before paying for the test.

## Known problems, worst first
0. A question can return `ok` and still miss a fact that would change the answer (`clarify`). The map warns.
   M4 must ask first, or treat such an answer as incomplete.
1. "USA: do A. All other locations: do B" in one paragraph is found but can't be split on screen.
   Splits also have to be repeated for each new version.
2. The caller must send the right facts about the person every time. There are no stored profiles
   with a history yet ("moved from Germany to France on 1 May").
   Nothing notices that a law changed and our policy didn't.
3. The publish screen can't set or end an override; only the API can.
4. Token counts are wrong for Japanese (3,405 characters counted as 333 tokens), so the size guard
   doesn't protect there, and word search finds nothing.
5. Whether questions still need translating is open: search by meaning works without it (log, step 14).
6. The large test set is now too easy for the search (69 of 69). It needs harder questions.
7. A date in the text of a question ("my trip on 12 May") is ignored; today's rule is used.
8. We ask for facts that don't change the answer: the question back is decided before the judge has looked.

## Questions for later
- **Speed:** translation (~2 s) and the judge (~10 s on real policies) dominate. Options: a dedicated
  reranker, fewer or shorter candidates, skipping steps that a question doesn't need.
- **Are the right chunks passed on?** The golden set measures it, for small knowledge bases so far. M4 must also check that
  the evidence is enough, not only related.
