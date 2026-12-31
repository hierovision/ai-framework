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
| 1 | Fix a clipping or cramped component by triangulating screenshot intent, computed CSS, the matched-styles winner, and the source rule; verify the objective padding delta and adherence | eval 1 |
| 2 | Apply a token color correction to the winning matched-styles rule, not the overridden rule, keeping specificity flat and adherence green | eval 2 |
| 3 | Snap a border-radius correction to the design-system token (md to lg) without hacking the cascade | eval 3 |
| 4 | Correct padding while protecting a sibling's bounding box and computed styles with the compare-evidence regression guard | eval 4 |
| 5 | Route a broad multi-surface restyle to `designing-architecture` instead of capturing and editing CSS | eval 5 |
| 6 | Decompose an ambiguous perceptual complaint into measurable density proxies, apply within-system easing, and hand the perceptual residue to `vision-critic-fast` as deferred/manual | eval 6 |

## Coverage math

6 mapped use cases / 6 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Capturing the evidence artifact** is `capturing-ui-evidence`; this skill consumes it and re-captures to confirm the delta.
- **Implementing a scoped code change or a plan-driven feature** is `implementing-features`; this skill owns the CSS correction.
- **A full restyle** routes to `designing-architecture`; it is not a correction.
- **Magic pixel values or `!important` force-wins** are never a use case — the adherence gate rejects them.
