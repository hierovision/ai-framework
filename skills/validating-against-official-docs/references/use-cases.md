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
| 1 | Validate an Azure SWA workflow against the authoritative docs and emit a cited adherence report (Adheres, Gaps, Confidence) without editing the artifact | eval 1 (deferred) |
| 2 | Validate a CI "fully secure" claim against GitHub Actions hardening docs and report cited gaps without taking the claim at face value | eval 2 (deferred) |
| 3 | Validate Supabase `db push` usage against migration docs (forward-only, serialized push) and report citations and confidence | eval 3 (deferred) |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Writing the validated artifact** is the producing skill (`designing-cicd`, `deploying-with-supabase`, `deploying-to-azure-swa`, `securing-ci`).
- **Reviewing a diff against a plan** is `reviewing-code`, not doc conformance.
- **Authoring tests** is the test trio; **fixing a gap** is `implementing-features`.
- **A claim with no citable vendor doc** is reported as unverifiable at low confidence rather than guessed.
- **All three evals are deferred** structural mappings; the mapping claims neither execution nor a passing run.
