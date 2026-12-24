# ADR-0011: Policies are ended or withdrawn, and old text is hidden, not deleted

- Status: Accepted
- Date: 2026-12-25
- Refines: SPEC §6 (`retired`)

## Context
Rules change often, and the right rule depends on the date of the event, not on today. "Retire"
removed a version for every date, so a question in August about March found nothing.

## Decision
1. **A changed rule:** publish a new version. It ends the old one on its own start date.
2. **End:** the policy stops, with no successor. It sets `effective_to`, the first day it no longer
   applies. Questions about earlier dates still find it.
3. **Withdraw:** published by mistake. The status becomes `retired` and it is never used again. The
   versions it had closed (`closed_by_version_id`) take over exactly the dates it leaves.
4. **Old chunks and vectors stay in the database.** The date and status filter runs before the
   search, so they never compete with current text.

## Alternatives rejected
- **Delete old chunks when a new version is published:** past dates could no longer be answered, and
  nobody could check why an old answer was given.
- **Overwrite chunks in place:** the same loss, and readers could see half-updated policies.
- **Keep every retired version searchable by date:** a mistake would keep giving wrong answers.
- **Rank newer text higher instead of filtering:** "usually the latest" isn't good enough.
- **Reopen by matching dates instead of storing a link:** it would also undo an end date that an
  editor chose.

## Consequences
- The database grows with every version. When that costs something: delete the vectors of versions
  that ended longer ago than the workspace's retention period, and keep the text.
- Really deleting (a workspace, or on legal request) is separate and not built yet (SPEC §18).
- Withdrawing a temporary version makes the earlier one apply only up to that version's end date.
  A gap is safer than a rule that nobody confirmed for those dates.
