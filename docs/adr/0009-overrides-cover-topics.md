# ADR-0009: An override covers topics, survives new versions, and is checked by the judge

- Status: Accepted
- Date: 2026-12-24
- Refines: PLAN §4.5 (an override needs an explicit `supersedes` relation)

## Context
`supersedes` set aside the whole target document. Two realistic cases gave wrong answers with a
confident status:
1. A German leave policy replaced a Global one that also covers bereavement. Germans asking about
   bereavement saw only annual leave, or "no policy covers this" with the judge on.
2. Version 2 of the German policy didn't repeat `supersedes`. The Global rule came back next to
   it. The publish screen has no field for relations, so an editor couldn't even repeat it.

## Decision
1. **By topic.** A replaced document's text is set aside only for topics that the replacing
   version covers in text that applies to this person. Untagged text is never set aside. Declaring
   `supersedes` with no shared topic is refused, because it would silently do nothing.
2. **Carried forward.** If a publish request leaves out `supersedes` or `supplements`, the new
   version keeps those of the document's previous version. An empty list ends them. Both are
   written to the audit log.
3. **Safety net.** The judge also reads the text that was set aside. If it answers better than any
   rule in force, `check_override` is true. If nothing in force helps at all, the status is
   `only_overridden`. The replaced text is still never returned as a rule that applies.

## Alternatives rejected
- **The most specific policy always wins:** drops minimums that apply as well (EU leave).
- **Relations between single clauses:** the most exact, but clause ids change with every version
  and editors would maintain dozens of links.
- **Topics alone:** tags are often too broad. Bereavement isn't a default topic, so that section
  inherits "leave" from its document. Hence the safety net.
- **Asking the judge which rule wins:** a model would decide which law applies. It only raises a flag.

## Consequences
- Without a judge there is no safety net: a too-broad tag still hides a rule. Production needs an
  approved reranker (ADR-0008).
- The judge reads more text, so it costs more per question.
- M4 must hand `only_overridden` and `check_override` to a person, not answer from them.
- Relations recorded before this change stop working where topics are missing.
