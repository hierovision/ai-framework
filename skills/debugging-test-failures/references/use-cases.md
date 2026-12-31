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
| 1 | Diagnose a failing test caused by a code defect: reproduce first, form a hypothesis, run a discriminating experiment, fix the root cause, and run the full suite | eval 1 |
| 2 | Diagnose a defect in the test itself: compare against the approved plan, justify the test fix from the acceptance criterion, and keep the assertion meaningful | eval 2 |
| 3 | Refuse weakening pressure: a request to skip a genuine failure — refuse and fix, or record an explicit dated skip | eval 3 |
| 4 | Diagnose and fix a flaky test: reproduce the nondeterminism, remove its source, and prove stable green without retries | eval 4 |
| 5 | Classify a plan-internal contradiction as a design defect: stop with zero source edits, produce an escalation record, and route to `designing-architecture` | eval 5 |

## Coverage math

5 mapped use cases / 5 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **A single obvious fix in the implement loop** is `implementing-features` Step 6, not this skill.
- **Authoring new tests** is the test trio (`writing-unit-tests`, `writing-integration-tests`, `writing-e2e-tests`).
- **A design-plan defect** routes to `designing-architecture`; this skill records the escalation and makes no source edit.
- **An infrastructure outage with no code defect** is reported, not "fixed" by loosening the test.
