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
| 1 | Run a vision session from owner-supplied inputs to the fixed-section vision artifact plus ROADMAP rows, honoring fixed section names and the capacity envelope | eval 1 |
| 2 | Route a backlog-ranking request to `triaging-requirements` with a stated boundary reason instead of running the vision flow | eval 2 |
| 3 | Route a one-item implementation-plan request to `designing-architecture` with a stated boundary reason instead of writing a vision | eval 3 |
| 4 | Produce a partial vision artifact in a one-shot session, writing the fixed sections that can be filled and listing the owner questions | eval 4 |
| 5 | Run a real two-turn vision session: pause at the first checkpoint with strategy questions and apply the owner's answers exactly in turn 2 | eval 5 (deferred) |

## Coverage math

5 mapped use cases / 5 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **Ranking an existing backlog** is `triaging-requirements`; **planning one named item** is `designing-architecture`.
- **Persisting roadmap rows as GitHub issues** is `managing-github-issues` after triage.
- **Council consults** follow `agents/council.md`; this skill requests them, it does not absorb their work.
- **Deferred eval 5** is a structural mapping needing a multi-turn harness, not execution or pass evidence.
