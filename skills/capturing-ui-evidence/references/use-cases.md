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
| 1 | Capture a running route's target (screenshots + computed CSS + matched-styles source map) deterministically through the bundled harness, then stop without interpreting | eval 1 |
| 2 | Capture an isolated component harness over file:// in component mode with the same evidence shape as a full route | eval 2 |
| 3 | Flag a fragile bare-CSS selector and prove deterministic recapture with two byte-equal runs plus a curated computed profile | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Diagnosing or fixing CSS** is `correcting-ui`; this skill captures evidence and does not interpret it.
- **Writing e2e tests** is `writing-e2e-tests`; this skill reuses its selector and auth-fixture doctrine.
- **Auditing accessibility** is `auditing-accessibility`; a capture can feed it, but the audit is its own pass.
- **A real-browser capture is deferred** where no chromium is available; the structural self-check is the in-harness proof, not a fabricated live artifact.
