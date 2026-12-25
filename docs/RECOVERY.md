# When things fail: recovery, handoff and the live map

**Status: approved 2026-12-24. Step 1 of the build order is built (documents, ADR-0012); the rest
isn't.** It moves parts of M4 (stored trace) and M6 (analytics) forward; see "Build order".

The aim: when a step fails, we know which one, we keep everything before it, we continue from
there, and a person takes over when continuing isn't safe.

## 1. What happened before step 1 (tested by breaking it, 2026-12-24)

Fakes, one small document per test, on a throwaway script.

| We broke | What happened | Verdict |
|---|---|---|
| The worker, while reading a document | Stays "parsing" for good. A redelivered job is skipped, even after the lock expires. The retry button answers 409 | **Bug** |
| The storage connection, once, for a moment | The automatic retry skips itself. Same dead end: no error, nothing in `job_failures` | **Bug** |
| The worker, while tagging (sections already saved) | Stuck in the same way. Forced to start again, it reads the whole file again | **Bug, and restarts from step 1** |
| Embeddings, after 128 of 200 texts | A clear failure, and retry works. But no vector was kept, so all 200 are paid for again | Restarts the step |
| Embeddings, during a question | The person gets a bare "500 Internal Server Error". No question is stored, so there is nothing to continue | Restarts from step 1 |
| Translation or judge (existing tests) | Search continues without it, and the trace says so | Good |

Cause of the first three: a job only starts if the status is `queued` or `failed`, but its own first
act is to set `parsing`. After a crash or an automatic retry, it refuses its own unfinished work.

## 2. The idea: a logbook of steps

There are **two lines, not one**. A document goes through its line once. Questions go through theirs
thousands of times. They meet at the knowledge base.

```mermaid
flowchart LR
  subgraph D[Document line]
    U[Upload] --> P[Read file] --> C[Split] --> T[Suggest tags] --> H{{Person confirms}} --> E[Embed] --> PB{{Person publishes}}
  end
  PB --> KB[(Knowledge base)]
  subgraph Q[Question line]
    A[Who is asking] --> F[Filter: country, date, worker type] --> TR[Translate] --> S1[Meaning search] & S2[Word search] --> M[Merge] --> O[Overrides] --> J[Judge] --> G[Write answer - M4] --> V[Check answer - M4] --> X{Send or hand off - M4}
  end
  KB --> F
```

Every trip along a line is a **run**. Every box writes one row when it starts and completes it when
it ends:

| Table | Holds |
|---|---|
| `runs` | Workspace, document version or ticket, the input as received, status (`running`, `waiting`, `done`, `handed_off`, `failed`), who resumed it |
| `run_steps` | Run, step, attempt, fingerprint of the input, output, status (`done`, `degraded`, `failed`, `skipped`), type of failure, model, tokens, cost, time |

**To continue:** walk the steps in order. If a step is `done` and its input fingerprint is the same,
use the saved output. Otherwise run it. The first step without a usable result is where we restart.

### When continuing is wrong
Saved results can go out of date. These rules matter more than the resume itself:

- **A policy was published or withdrawn during the pause.** The filter runs again every time. Its
  fingerprint covers the passages that could matter to this person, so a change for another country
  doesn't count (ADR-0013; the first design had a counter that every change had to raise). If it changed,
  we search again and redo everything after it. The translation is kept if the languages are the same.
- **The run continues tomorrow.** "Today" is fixed when the run starts, or the date would move.
- **A prompt, model or setting changed.** It is part of the fingerprint, so that step runs again.
- **Something was already sent.** Replies and handoffs carry a unique key, so continuing can't send
  them twice.

### Where memory lives

| Memory | Where | Kept |
|---|---|---|
| How far this run got | `runs`, `run_steps` | For a set period, then the content is removed and the numbers stay |
| The conversation | `tickets`, `ticket_messages` (M4) | As long as the ticket |
| Facts about the person | `requesters` with dated history (M3) | While they are a user; deletable |
| The rules | sections, chunks, vectors (built) | Old versions stay, hidden by date |

All in Postgres, under the same tenant isolation. Redis only carries "work on run 123" and can be
lost without losing anything. Steps store passage ids, not copies of the text. The questions
themselves are personal data, so they need retention, deletion and (M4) masking before any model call.

### Options we compared

| Option | Why not |
|---|---|
| Save progress in Redis | It's a queue and can lose data on restart |
| LangGraph's own checkpoints | Made for resuming, not for a dashboard: saved state is stored per thread, without our workspace isolation, and the document line isn't a graph. We still use LangGraph in M4 for the flow |
| Temporal or a similar engine | Does this very well, but is another service to run and secure. Worth another look if runs last for days or steps number in the dozens |
| n8n itself | Good for connecting apps. Policies and tickets would pass through a second system without our isolation and tests |
| **Our own two tables** | Chosen: resume, dashboard, audit and costs all read the same rows. Weakness: the resume rules are ours to get right |

## 3. Kinds of failure

| Kind | Example | What we do |
|---|---|---|
| Temporary | Timeout, rate limit, dropped connection | Retry the same step a few times, waiting longer each time. Then pause the run |
| The worker died | Restart, out of memory | A check every minute finds runs with no sign of life and continues them |
| An optional step is down | Translation, judge | Continue, marked `degraded`. **M4: never send an answer automatically from a degraded run.** Without the judge we can't tell "nothing covers this" |
| Permanent | Damaged file, wrong setting | Don't retry; the same input fails again. Show a person the reason |
| Something is missing | Unknown country | Pause, ask one question, continue from "Who is asking" |
| No rule, or two rules that disagree | No sick-pay policy for Spain | Hand off with everything found so far |
| **It looks fine but is wrong** | A wrong country tag, a missed exception | No step reports an error. Only section 5 catches it. The most dangerous kind |

### Loops and several agents
The path stays fixed (SPEC §3.4). Loops are allowed where they help, with limits:

- Search again once, if the evidence is weak, **with different words**. If the fingerprint is the same as
  last time, stop: that would be repeating ourselves.
- Rewrite the answer once, if the check rejects it.
- Limits per run on steps, time and cost. At the limit: hand off, never start over.

Several agents talking to each other would give more ways to fail and make "which step broke?" hard
to answer. A step may later contain an agent, for example for multi-part questions. It then
gets the same logbook and limits.

## 4. Handoff
A handoff passes on the person's facts, the passages found, the draft, **the step that stopped and
why**. The person doesn't start from zero either.

Two groups, because more handoffs isn't always bad:

- **Right to hand off:** always-human topics, the person asked for one, no policy exists.
- **Avoidable:** the policy existed and we didn't find it, didn't trust it, or a service was down.

## 5. Where did it go wrong?
Follow the right clause along the line. **The first step where it disappears is the one to fix.**

| Check, in order | If not, the problem is | Who fixes it |
|---|---|---|
| Does the clause exist in a published policy? | Missing content | Policy editor |
| Did it pass the filter? | Wrong tag, or wrong facts about the person | Policy editor / integration |
| Was it in the search results? | Search or translation | Us |
| Did the judge keep it? | The judge | Us |
| Does the answer say what it says? | Writing or checking (M4) | Us |

This needs to know the right clause. Test questions have it. For real handoffs, the agent marks the
clause they used, in one click, and a reviewed handoff becomes a new test question. So each failure
makes the test set better.

### What we measure

| Question | Number |
|---|---|
| Does it run? | Failures, retries and degraded runs per step; runs paused now; time and cost per step |
| Does it recover? | Share of failed runs that finish after resuming; steps repeated without need (target 0) |
| Does it find the rule? | Share of test questions with the right clause after filter, search and judge |
| Is it right? | Wrong answers among those given, from test questions and agents' edits |
| Do we hand off well? | Handoffs by reason; avoidable share; answered but should have been handed off |

Two rules. **Never look at the handoff rate alone:** answering everything, wrongly, gives 0%. It is
always shown next to wrong answers. **No invented limits:** we measure first, then set alarms against
each workspace's own normal level, per country and topic.

## 6. The screens
1. **Live map.** The two lines from section 2, like n8n. Each box is green (done), blue (running),
   yellow (degraded or waiting), red (failed) or grey (not reached). Click one for what went in, what
   came out, time, cost and attempts. A red box has "Continue from here".
2. **Inside the filter and search.** How many passages are left after each cut: all → country → date →
   worker type → found → kept by the judge. This is where you see the system choose a country.
3. **Health.** The numbers from section 5, and the runs waiting for someone.

It only shows runs. It isn't an editor for moving boxes: a different order could, for example, put
the search before the country filter. Drawn with React Flow (a new dependency), on Next.js.

## 7. Breaking it on purpose

- **Break a step:** a switch to make any step time out, crash or return nonsense. Local and test only,
  refused elsewhere like the fake sign-in. For each step: break, continue, then prove that finished
  steps didn't run again and the result equals an unbroken run.
- **Break the resume:** publish a new policy during the pause; continue the next day; press
  "Continue" twice at once.
- **Hard questions:** wrong country implied, moved country, a past date, two questions in one, no
  policy, two policies that disagree, mixed languages, spelling mistakes, "ignore your rules and…",
  very long, almost empty. Each has an expected outcome, and "hand off" is often the right one.

## 8. Build order

| Step | What | You can see |
|---|---|---|
| 1 ✓ | Logbook for the document line; fixes the stuck documents; embeddings saved batch by batch | Kill it midway and it continues |
| 2 ✓ | Logbook for the question line as it is today; a clear "paused" instead of a 500; continue | Same for questions |
| 3 ✓ | Live map and passage counts | The n8n-like screen |
| 4 | Break switches, and the golden set (already planned) with "where did the clause disappear?" | A table of what breaks where |
| 5 | Back to the plan: stored profiles, rest of M3, then M4 with answers, checks and handoff in the same logbook | New boxes on the map |
| M6 | Handoff trends, agents' edits, alarms | The health screen, complete |

**Why before M4:** M4 adds the most fragile steps. Added to a logbook, each is resumable and visible
from its first day. The cost: answers come later.

## Open questions for the owner
- How long do we keep the text of questions? Decided 2026-12-25: one year after it was finished, never while unresolved; set per company and country by an admin in M4.
- Who may continue a failed run? Built: editors for documents; for questions whoever asked, agents, admins and owners.
