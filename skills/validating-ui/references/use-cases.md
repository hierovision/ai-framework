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
| 1 | Validate a changed visible flow in-loop: author or adapt a complete journey, run the browser harness with blocking console errors and warnings, archive evidence, and consult `council-ux`, or record an honest browser deferral | eval 1 |
| 2 | Skip runtime validation for a change with no visible UI: record the explicit "no visible UI" negative and do not invoke `council-ux` on an empty flow | eval 2 |

## Coverage math

2 mapped use cases / 2 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Authoring e2e specs** is `writing-e2e-tests`; **capturing CSS evidence** is `capturing-ui-evidence`.
- **Axe accessibility audits** are `auditing-accessibility`; **fixing UI defects** is `correcting-ui` or `implementing-features`.
- **Screenshot sign-off** is human-owned at the manual-validation handoff, never an automated gate.
- **A fabricated verdict, evidence, or deferral** is never a use case; the harness writes the record.
