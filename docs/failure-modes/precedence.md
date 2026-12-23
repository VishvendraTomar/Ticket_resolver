# Failure modes: precedence

Scope: which rule wins when several apply to the same person
(`app/retrieval`, PLAN §4.5).

The invariant: **a rule is set aside only because an editor said so
(`supersedes`), never because another one looks more specific. What was set
aside stays visible.**

| # | How it fails | How we detect it | What the system does instead | Test that proves it |
|---|--------------|------------------|------------------------------|---------------------|
| 1 | The Global rule is returned next to the German rule that replaces it | `supersedes` relation from a version in force for this person | The replaced text moves to `overridden`, with the version that replaced it | `test_retrieval.py::test_country_policy_overrides_global` |
| 2 | An EU minimum that applies *as well* is dropped | `supplements`, or no relation | Both are kept, labelled with their level | `test_retrieval.py::test_supplement_is_kept` |
| 3 | The Global policy gets a new version, and every country's override silently stops working, because relations point at versions | — | A relation covers every version of the target document | `test_retrieval.py::test_override_survives_a_new_global_version` |
| 4 | An override that doesn't apply to this person (employees only) hides the Global rule from a contractor | The overriding version must itself pass the filter | No override, so the Global rule stays | `test_retrieval.py::test_override_needs_to_apply_to_the_person` |

## Not covered yet
- A new version of the *country* policy must declare `supersedes` again; the
  editor isn't prompted if they forget.
- Overrides cover whole documents, not single topics or clauses.
- Two equally specific rules that conflict are both returned; escalating them is M4.
