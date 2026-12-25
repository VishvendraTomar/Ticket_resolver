# ADR-0013: Questions are stored and continue after a failure

- Status: Accepted (owner's go-ahead 2026-12-24)
- Date: 2026-12-25
- Extends: ADR-0012. Design: [RECOVERY.md](../RECOVERY.md), step 2

## Context
A question that failed halfway was gone: the person got a bare 500, and the finished steps (a
translation, a judge's verdict) were paid for again when they asked again.

## Decision
- **A `questions` row before the first model call**, and a run in the same logbook as documents. A run
  belongs to exactly one version or one question.
- **Five steps:** filter, translate, search, judge, decide. Each has a result that can be saved.
- **A failure is an error, not a result.** An outage returns 503 `paused` with the question's id. A 200
  with an empty list could be read as "no policy covers this", which is the worst mistake we can make.
- **The filter always runs again; its fingerprint decides about the rest.** It is a hash of the passages
  that could matter to this person, plus overrides, facts and glossary. This replaces the "knowledge
  version" counter from the design: nobody can forget to raise it, and a new French policy doesn't
  invalidate a German question.
- **The date it was asked is stored**, so continuing tomorrow answers for today.
- **Automatic tries:** 6, waiting 1 to 16 minutes in between. A person can continue sooner, and also
  after that.
- **The result keeps passage ids, not text.** Published text never changes, so it can be shown again.
- **Content is removed a year after a question was finished** (`QUESTION_RETENTION_DAYS`): the question,
  the person's facts, the results. Status, counts and times stay. Unfinished and failed questions are
  never removed (owner, 2026-12-25). A period per company and country, set by an admin, comes in M4. It
  won't be read from a policy by a model: one misreading would delete data for good.
- **Questions are private** (owner, 2026-12-25): whoever asked, agents, admins and owners. This is
  stricter than SPEC §2, which lets viewers/auditors read answers and evidence; how auditors get
  that back is decided with tickets in M4.

## Alternatives considered
- **Retry inside the request:** hides short hiccups, but the person waits, and a crash still loses all.
- **Answer every question in the worker:** simpler recovery, but the caller has to poll. Tickets will work
  that way (M4); a person at a screen wants the answer now.
- **Return 200 with `status: "paused"`:** one forgotten check in a caller turns an outage into "no policy".

## Consequences
- The API and the worker need the same models and settings. compose.yaml shares them in one block.
- `/retrieve` writes to the database several times per question. Small next to the model calls.
- Questions are personal data at rest. Masking comes with M4; until then, test data only.
