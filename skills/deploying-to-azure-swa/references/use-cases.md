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
| 1 | Repair an existing Azure Static Web Apps workflow: preview-per-PR trigger, prod on push to main, `skip_app_build` for Vite, token from secrets, gated stop | eval 1 |
| 2 | Design a new SWA deployment with a preview-per-PR topology and capture `static_web_app_url` for e2e, ending at the approval question | eval 2 |
| 3 | Bound a custom-domain question out of the deploy action: domains are configured out-of-band via `az staticwebapp hostname` or SWA config | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **CI topology, triggers, and job DAG** are `designing-cicd`; this skill fills the SWA deploy step.
- **Token and secret hardening** is `securing-ci`; this skill sources the token from secrets and routes the hardening.
- **Running e2e against the preview** is `writing-e2e-tests`; this skill hands off the `static_web_app_url`.
- **Non-SWA clouds** are `deploying-with-supabase`; **application code** is `implementing-features`. This skill never promotes prod itself.
