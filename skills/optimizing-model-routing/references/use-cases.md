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
| 1 | Run the full model-routing rebind pass: gather catalogs and benchmark evidence, rank per role, present findings, wait for approval, then apply exactly the approved table and verify | eval 1 (deferred) |
| 2 | Review a single role's seat (planner) against the evidence without changing bindings | eval 2 (deferred) |
| 3 | Apply a user-modified approval exactly, recording the modified binding as what landed, and verify the applied table | eval 3 (deferred) |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **One-off model choice in a consumer project's config** is just an edit, not this skill's library-routing pass.
- **Changing an agent's prompt or persona** is authoring work; **adding a new role or agent** is authored first and routed later.
- **Price or deprecation lookup only** reads the watch tables in `reference/model-routing.md`.
- **All three evals are deferred** structural mappings; no live model call or pass claim is made by the mapping.
