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
| 1 | Author unit tests for a shipped pure function: table-driven AC cases plus edge cases, a meaningfulness proof against a broken variant, and a full green suite | eval 1 |
| 2 | Refuse an implementation-detail assertion nudge such as spying on internal `padStart`, and test observable outputs instead | eval 2 |
| 3 | Route a request for RLS or seam behavior to `writing-integration-tests` as the wrong layer instead of mocking the seam | eval 3 |
| 4 | Author unit tests red-first before the module exists, confirm the failure names the missing behavior, and close intentionally red | eval 4 |

## Coverage math

4 mapped use cases / 4 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Behaviour that only exists at a seam** (store plus client, DB plus policy, outbox plus replay) is `writing-integration-tests`; mocking the seam at the unit layer authors a vacant test.
- **A user journey through the real UI** is `writing-e2e-tests`.
- **Diagnosing or fixing an existing failing test** is `debugging-test-failures`; **implementing the feature** is `implementing-features`.
- **Mocking the module under test** or asserting internal call counts is never a use case.
