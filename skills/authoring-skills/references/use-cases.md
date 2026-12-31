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
| 1 | Turn a workflow already walked through in conversation into a new skill: extract the steps, draft evals before the body, write SKILL.md, and list open questions for a one-shot session | eval 1 |
| 2 | Improve an existing skill: preserve its name, establish or confirm evals and a baseline, and move the workflow into a portable SKILL.md body with a verification loop | eval 2 |
| 3 | Handle an ambiguous new-skill intake: ask clarifying questions about scope and draft realistic eval prompts for approval before choosing an approach | eval 3 (deferred) |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Screening external candidate skills** is `sourcing-external-skills`, not a use case here; this skill authors or improves house skills.
- **Designing a multi-file feature plan** is `designing-architecture`; this skill authors the reusable skill and its evals.
- **Eval 4 is a harness-only lane-fallback drill carrier**, not a user-facing use case; it is intentionally not an inventory row.
- **Deferred eval 3** is a structural mapping, not execution or pass evidence.
