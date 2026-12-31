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
| 1 | Repair a Supabase deploy workflow: serialize `supabase db push` in one migrate job with concurrency, make deploy need migrate, and remove the parallel-push matrix | eval 1 |
| 2 | Design a new Supabase CI topology with staging and prod projects, a staging canary, per-PR branching previews, and per-environment migration modes | eval 2 |
| 3 | Hold forward-only migrations: refuse to edit or reorder an already-applied migration and route to a new migration instead | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **CI topology and triggers** are `designing-cicd`; this skill fills the Supabase migration and deploy step.
- **Token and secret hardening** is `securing-ci`; this skill keeps the access token in secrets and routes the hardening.
- **Non-Supabase clouds** are `deploying-to-azure-swa`; **application code** is `implementing-features`.
- **Running `supabase db push`** is never a use case here: the skill is gated and stops at the approval question.
