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
| 1 | Harden a workflow's permissions, secret handling, and action pins: minimal permissions, no token echo, pinned actions, gated stop | eval 1 |
| 2 | Advise on environment-scoped secrets, OIDC over PATs, and required status checks for PR gates without editing the workflow | eval 2 |
| 3 | Refuse floating action refs such as `@latest` and recommend SHA pinning with a version comment, explaining the trade-off | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **CI topology, triggers, and job DAG** are `designing-cicd`; this skill hardens credentials and supply-chain posture.
- **Cloud deploy token specifics** belong to `deploying-with-supabase` and `deploying-to-azure-swa`.
- **Reviewing a CI diff** against the design is `reviewing-code`; **implementing the workflow** is `implementing-features`.
- **Multi-lens council review** is `agents/council.md`; this skill is single-discipline hardening and never edits or runs the pipeline itself.
