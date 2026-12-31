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
| 1 | Establish a roadmap from multiple sources (file, Jira, pasted text): categorize, dedupe and merge, score impact × urgency, write the 13-column schema, and surface the top priorities | eval 1 |
| 2 | Refresh an existing roadmap: merge new issues, mark shipped items done with dates, preserve open IDs and scores, and close the source loop | eval 2 |
| 3 | Triage against a custom rubric without adding a source: switch scoring, apply the user's threshold, and record the rubric and proposed cuts | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Creating the vision and outcome themes from scratch** is `facilitating-product-vision`; this skill ranks and merges.
- **Persisting roadmap rows as GitHub issues** is `managing-github-issues`.
- **Writing a spec for one feature or one issue** is `refining-issue-acceptance` or `designing-architecture`.
- **Pure backlog export with no ranking intent** is not a use case; this skill produces a ranked, durable roadmap.
