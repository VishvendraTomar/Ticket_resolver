# ADR-0010: Sections for several places are found by rules and split by a person

- Status: Accepted
- Date: 2026-12-24
- Refines: SPEC's jurisdiction filter, which works on whole chunks

## Context
The jurisdiction filter checks a chunk's tag, not its words. A table with a row per country in a
Global document is one Global chunk, so someone in France also gets Germany's row. The SQL filter
does what it should; the tag is too coarse. Real handbooks do this often.

## Decision
1. **Find** place names used as labels (table rows and columns, headings, "USA: …", "For team
   members in …") with fixed rules and a public list of country names (Babel/CLDR), in English and
   the document's language.
2. **Refuse to publish** until each such section is tagged for its place, split, or confirmed by
   name. There is no "confirm all".
3. **The editor splits.** Codes found in the text are prefilled. An ambiguous name ("Georgia") is
   left open. Every row and paragraph must be placed. Splitting undoes the tag confirmation.

## Alternatives rejected
- **AI splits automatically:** a wrong split gives someone another country's rule, with the right
  tag on it, so no later step can notice.
- **AI finds them:** it costs a call per section and can differ between runs. Rules are free,
  repeatable and testable. Worth another look if the rules miss too much.
- **Split every table by row on upload:** most tables aren't about places, and rows lose context.
- **Filter rows when answering:** the tag, the search index and the shown source would disagree.
- **Only warn:** the tagging notes already told editors to look, and nothing checked.

## Consequences
- Publishing a messy handbook takes more work, once per version: splits aren't carried forward.
- "USA: do A. All other locations: do B" in one paragraph can't be split. Tags also have no
  "everyone except", so a person in the US still sees B.
- A place named only inside a sentence isn't found.
