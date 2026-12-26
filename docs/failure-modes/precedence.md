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
| 5 | The override hides rules the replacing policy says nothing about (a German leave policy hides Global sick pay) | — | Only topics the replacing version covers, for this person, are set aside. `supersedes` without a shared topic is refused | `test_overrides.py::test_override_covers_only_the_topics_it_has`, `::test_override_needs_a_shared_topic` |
| 6 | A new version of the *country* policy doesn't repeat `supersedes`, so the Global rule comes back | — | Relations are carried over unless the editor sends an empty list; both are audited | `test_overrides.py::test_new_version_keeps_its_relations`, `::test_editor_can_end_an_override` |
| 7 | A tag is too broad (a bereavement section inherits "leave"), so a rule is still hidden | The judge also reads what was set aside | `check_override: true` if it answers better than any rule in force; status `only_overridden` if nothing in force helps. It is never returned as a rule that applies | `test_overrides.py::test_only_a_set_aside_rule_answers`, `::test_replaced_rule_that_answers_better_is_flagged`, `::test_normal_override_is_not_flagged` |

## Not covered yet
- #7 needs a judge. Without one, a too-broad tag hides the rule silently.
- The publish screen can't set or end relations; only the API can.
- Two equally specific rules that conflict are both returned; escalating them is M4.
