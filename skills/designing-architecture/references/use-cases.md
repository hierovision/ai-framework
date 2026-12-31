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
| 1 | Plan one roadmap item end-to-end: research the repo, revise an existing draft in place, write observable ACs plus Files to Modify and Verification, and stop at approval | eval 1 |
| 2 | Clarify an ambiguous feature identity before drafting: ask the splitting questions and only write a plan once every acceptance criterion is verifiable | eval 2 |
| 3 | Design a schema-touching feature with stack defaults: schema as source of truth, generated types, RLS, offline/PWA concerns, and a full plan | eval 3 |
| 4 | Plan a no-UI maintenance item: record the explicit `council-ux` skip in History and ground the plan in the actual schema and types | eval 4 |

## Coverage math

4 mapped use cases / 4 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **A trivial single-file edit** needs no design pass; just edit it.
- **Ranking or reconciling a backlog** is `triaging-requirements`, not a design pass.
- **Designing a CI/CD or deploy pipeline** is `designing-cicd` and its deploy siblings.
- **Implementing an approved plan** is `implementing-features`; this skill writes the plan and stops at approval.
