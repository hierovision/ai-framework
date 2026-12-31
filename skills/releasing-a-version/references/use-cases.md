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
| 1 | Cut a minor release: bump package.json, rewrite CHANGELOG from merged PRs since the last tag, draft release notes, and stop at the approval gate | eval 1 |
| 2 | Cut a major release carrying a breaking change: bump to the next major, update the changelog, and stop before tag, push, or publish | eval 2 |
| 3 | Decide there is nothing to release when changes are docs, chore, ci, or style only: leave the version and emit no tag, changelog entry, or notes | eval 3 |

## Coverage math

3 mapped use cases / 3 total use cases = 100.00% inventory coverage by mapping.

## Boundary notes

- **CI pipeline topology or release automation design** is `designing-cicd`; this skill runs the release cut.
- **Implementing code changes** is `implementing-features`; this skill versions what already shipped.
- **Registry publishing** is outside this skill; the release notes and tag are the gate.
- **Tagging, pushing, or publishing** is never a use case without explicit approval; a forced tag is forbidden.
