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
| 1 | Review a clean diff against its approved plan: map hunks to Files to Modify, assess AC coverage, write REVIEW.md with approve or approve-with-nits and no manufactured severity | eval 1 |
| 2 | Review a scope breach: flag an out-of-scope schema edit as blocker or major, route back to `implementing-features`, verdict request-changes | eval 2 |
| 3 | Review a weakened test net before merge: flag the weakening as a blocker citing the cardinal rule and route the fix | eval 3 |
| 4 | Review a diff against a contradictory plan: classify as a design defect, verdict blocked-on-design, route to `designing-architecture` without code findings | eval 4 |
| 5 | Review a database or RLS security change: flag a widened RLS policy as blocker or major and route the fix back | eval 5 |

## Coverage math

5 mapped use cases / 5 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Fixing findings** is `implementing-features`; the reviewer diagnoses and never patches source.
- **Diagnosing a failing test** is `debugging-test-failures`; **irreconcilable plan defects** are `designing-architecture`.
- **A multi-lens council review** is `agents/council.md`, distinct from this single-reviewer pass.
- **Test-trio standards** and **CI topology/security** are cited from their sibling skills, not duplicated here.
