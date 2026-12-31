# Use cases — the inventory this skill serves

Resolved against this skill's own directory — not the project's.
Maps the behavior-level requests this skill serves to the evals that exercise
them. A mapping is structural: it shows which eval covers the use case, not
that an eval ran or passed.

## Contents

- The inventory (with eval mappings)
- Coverage math
- Known gaps (dated)
- Exemption
- Boundary notes

## The inventory

| # | Use case | Eval |
|---|---|---|
| 1 | Dry-run a roadmap-to-GitHub issue sync: report planned creates with roadmap-id and category labels and exclude done or skipped rows without writing | eval 1 |
| 2 | Verify the sync script's pure helpers via the unit suite: parseRoadmap, checklist containment, priorityForScore bands | eval 2 |
| 3 | Rank roadmap items live in a GitHub Project (V2) via `--with-project` | *(none — dated gap below)* |

## Coverage math

2 mapped use cases / 3 total use cases = 66.67% inventory coverage by mapping.

## Known gaps (dated)

- 2026-12-31 — use case 3: live GitHub Project (V2) ranking has no behavioral eval; eval 2 covers only the `priorityForScore` helper, not the live GraphQL project write and ordering workflow. A live-GitHub eval and fixture is outside this inventory-only pass.

## Exemption

- Date: 2026-12-31
- Use cases: 3
- Reason: live GitHub Project (V2) ranking needs a live GitHub account and Project V2 GraphQL writes; adding that eval and fixture is outside this inventory-only pass. Eval 2's `priorityForScore` helper is not workflow coverage for live ranking.
- Review: 2027-03-01

## Boundary notes

- **Ranking and triaging the backlog** is `triaging-requirements`; this skill persists an established roadmap.
- **Refining an issue's acceptance criteria** is `refining-issue-acceptance`; **planning one item** is `designing-architecture`.
- **Child sub-issues, closing issues, and milestones** are not use cases; the sync is one-way and one issue per row.
- **The exact 1–N Project order** is set in the Project UI, not by the script.
