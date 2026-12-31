# Use cases — the inventory this skill serves

Resolved against this skill's own directory — not the project's.
Maps the behavior-level requests this skill serves to the evals that exercise
them. A mapping is structural: it shows which eval covers the use case, not
that an eval ran or passed.

## Contents

- The inventory (with eval mappings)
- Coverage math
- Boundary notes

## The inventory

| # | Use case | Eval |
|---|---|---|
| 1 | Refine a roadmap-backed GitHub issue into a short description plus observable, test-tagged ACs, writing the proposed body for review | eval 1 |
| 2 | Spec a vague free-text issue: treat it as valid input, write behavior ACs, tag test types, and leak-check before dry-run | eval 2 |
| 3 | Refine an issue's title and body with dry-run default and an apply gate that refuses when AC validation fails | eval 3 |
| 4 | Verify the refine-issue.mjs validation helpers (findLeaks, analyzeAcs, validateRefined) via the unit suite | eval 4 |

## Coverage math

4 mapped use cases / 4 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Creating issues from a roadmap** is `managing-github-issues`; **ranking the backlog** is `triaging-requirements`.
- **Turning refined ACs into a build plan** is `designing-architecture`; this skill stops at the spec.
- **Implementing the described change** is `implementing-features`.
- **Writing the actual tests** is the test trio referenced by the AC tags.
- **A live GitHub edit** never happens without explicit confirmation; dry-run is the default.
