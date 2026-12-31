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
| 1 | Repair a CI/CD topology: make deploy need migrate, add queueing concurrency, gate prod with a protected environment, and keep the test gate intact | eval 1 |
| 2 | Design a gated new topology: PR validation, `workflow_dispatch` or `workflow_run` prod promotion with human review, and per-job concurrency | eval 2 |
| 3 | Scope a minimal PR test gate: `pull_request` trigger with cancel-in-progress and no invented deploy, environment, or migration job | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Writing application code** is `implementing-features`; this skill designs the pipeline and stops at approval.
- **Reviewing a CI diff** against the design plan is `reviewing-code`.
- **Authoring tests** is the test trio; this skill decides where and whether e2e runs, not its contents.
- **Cloud deploy specifics** are `deploying-with-supabase` or `deploying-to-azure-swa`; **credential hardening** is `securing-ci`.
