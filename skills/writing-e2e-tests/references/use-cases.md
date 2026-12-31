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
| 1 | Author a standard user-journey e2e spec with role, accessible-name, or testid selectors, condition waits, the auth fixture, and AC mapping, then verify structurally | eval 1 |
| 2 | Author an offline PWA journey driving `context.setOffline` with visible queued and synced assertions and the auth fixture | eval 2 |
| 3 | Route a pure-function e2e request to `writing-unit-tests` as the wrong layer instead of writing a browser spec | eval 3 |
| 4 | Author an e2e spec red-first before the route exists, prove the would-be red names the missing UI behavior, and record the mode note | eval 4 |

## Coverage math

4 mapped use cases / 4 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Isolated logic** is `writing-unit-tests`; **a seam such as store plus client or DB plus policy** is `writing-integration-tests`.
- **Diagnosing failing tests** is `debugging-test-failures`; **implementing the feature** is `implementing-features`.
- **Where e2e runs** and the PR-preview target are owned by `designing-cicd` and the deploy skills.
- **A bare CSS selector or a fixed timeout** is never a use case; selectors and condition waits follow the doctrine.
