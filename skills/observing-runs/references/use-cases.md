# Use cases — the inventory this skill serves

Resolved against this skill's own directory — not the project's.
Maps the behavior-level requests this skill serves to the evals that exercise
them. A mapping is structural: it shows which eval covers the use case, not
that an eval ran or passed.

## Contents

- The inventory (with eval mappings)
- Coverage math
- Known gaps (dated)
- Exemption
- Boundary notes

## The inventory

| # | Use case | Eval |
|---|---|---|
| 1 | Emit one schema-valid run-log record through `log_run.py` for a completed eval run, with the ROI guardrail stated out-of-band | eval 1 |
| 2 | Produce the coverage-gap report over eval run logs: zero-eval skills, deferred evals, and quarantined evals | eval 2 |
| 3 | Retain and prune run logs on the default 30-day window, keeping only rolled-up aggregates | *(none — dated gap below)* |

## Coverage math

2 mapped use cases / 3 total use cases = 66.67% inventory coverage by mapping.

## Known gaps (dated)

- 2026-12-31 — use case 3: run-log retention and pruning has no behavioral eval mapping; the offline unit coverage in `scripts/test_prune.py` is not an eval mapping. A pruning eval and fixture is outside this inventory-only pass.

## Exemption

- Date: 2026-12-31
- Use cases: 3
- Reason: retention and pruning is exercised by `scripts/test_prune.py` unit tests, not a behavioral eval; adding a pruning eval and fixture is outside this inventory-only pass.
- Review: 2027-03-01

## Boundary notes

- **Feeding run-log content back into the agent's context window** is never a use case; all consumers are out-of-band.
- **Per-internal-sub-step tracing** and **raw prompt, output, or tool-call transcripts** are not use cases; emission is once per run, failure detail capped.
- **External telemetry services or databases** are not a use case; logs stay file-based.
- **The run-log schema** is owned by `references/schema.md`; other skills emit through `log_run.py`, they do not redefine it.
