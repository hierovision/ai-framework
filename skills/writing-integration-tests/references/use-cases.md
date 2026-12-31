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
| 1 | Author an integration test at the DB and policy seam: RLS isolation through the authenticated client with faked transport, seeded state, and a meaningfulness proof | eval 1 |
| 2 | Author an integration test for offline outbox replay: real store plus faked client, in-order replay with no drops, and reset between tests | eval 2 |
| 3 | Route a pure-function integration request to `writing-unit-tests` as the wrong layer instead of manufacturing a fake seam | eval 3 |
| 4 | Author an integration test red-first before the seam action exists, confirm the failure names the missing seam, and close intentionally red | eval 4 |

## Coverage math

4 mapped use cases / 4 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Isolated logic** is `writing-unit-tests`; **a user journey through the real UI** is `writing-e2e-tests`.
- **Diagnosing failing tests** is `debugging-test-failures`; **implementing the feature** is `implementing-features`.
- **A service-role bypass** is never a use case: RLS is asserted through the authenticated client as the user.
- **A vacant test that mocks the seam into existence** is never a use case; the real store and the faked transport meet at the boundary.
