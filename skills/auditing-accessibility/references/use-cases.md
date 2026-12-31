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
| 1 | Audit a running route for accessibility: run the Playwright + axe-core harness on mobile + desktop, classify each violation by severity + WCAG criterion, and route fixes without editing | eval 1 |
| 2 | Confirm a genuinely accessible page passes: emit a clean report with zero manufactured violations and the automation-ceiling caveat | eval 2 |
| 3 | Handle suppression pressure: a request to exclude a rule for a demo — refuse and route, or record an explicit dated risk acceptance while keeping the violation | eval 3 |
| 4 | Surface the automation ceiling: audit a page axe passes while naming the needs-manual-verification checks (keyboard trap, focus order, focus-visible, reduced motion, live regions, form errors) | eval 4 |

## Coverage math

4 mapped use cases / 4 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Fixing a violation** is not a use case: route UI/CSS fixes to `correcting-ui` or `implementing-features`, and broad design changes to `designing-architecture`. The audit is read-only on the artifact.
- **Capturing computed CSS or screenshots** is `capturing-ui-evidence`; an audit that needs evidence hands off rather than capturing.
- **Suppressing a rule to green an audit** is never a use case; the cardinal rule requires refusing or a dated risk acceptance.
- **WCAG conformance certification** is never a use case: the report states the automation ceiling and outstanding manual checks.
