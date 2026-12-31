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
| 1 | Execute an approved plan: implement Files to Modify, run Verification, record History, present the manual handoff, and stop before git | eval 1 |
| 2 | Refuse scope creep: cite the plan's Excluded list, record the request as a follow-up, and implement only in-scope files | eval 2 |
| 3 | Proceed on a mechanical deviation: correct a wrong path to the project convention, record a dated History note, and otherwise follow the plan | eval 3 |
| 4 | Stop on a contract-breaking plan mismatch: report the untestable criterion, route back to `designing-architecture`, and edit no source | eval 4 |
| 5 | Author red-first acceptance tests before implementation, confirm the natural failure, then implement to green | eval 5 |
| 6 | Detect a wrong-reason red: fix a broken test setup, re-confirm the red names the missing behavior, then implement | eval 6 |
| 7 | Rebalance a wrong-layer test in the coverage gate: re-author at the integration seam, re-prove meaningfulness, and record the rebalance | eval 7 |
| 8 | Conclude the coverage gate with an explicit no-gap result instead of padding tests | eval 8 |
| 9 | Expand the net on a real implementation-revealed gap with one targeted test and a break/restore proof | eval 9 |
| 10 | Record a manual-only AC honestly in the red evidence and handoff instead of forcing an automated test or dropping it | eval 10 |

## Coverage math

10 mapped use cases / 10 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Designing or revising the plan** is `designing-architecture`; this skill consumes an approved plan.
- **Reviewing the diff** is `reviewing-code`; this skill does not review itself.
- **Authoring tests** belongs to the test trio; this skill invokes it and rebalances under the coverage gate.
- **Non-converging test failures** are handed to `debugging-test-failures`.
- **Git commit, push, PR, and merge** are the user's call unless requested; this skill stops at the manual-validation wait.
