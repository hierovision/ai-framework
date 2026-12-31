# Use-case inventory format

The durable contract for every skill's `references/use-cases.md`. The
mechanical authority is `scripts/check_use_case_inventories.py`, imported by
`validate_skill.py` so direct validation, the pre-commit hook, and CI cannot
drift.

## Contents

- Canonical shape
- Mechanical rules
- Coverage math
- Deferred mappings
- Dated gaps and exemptions
- Valid example
- Invalid examples
- Validator command

## Canonical shape

```markdown
# Use cases — the inventory this skill serves

<skill-relative reading guidance; a mapping is structural, not a claim that an
eval ran or passed>

## Contents

- The inventory (with eval mappings)
- Coverage math
- Known gaps (dated)        # only when an unmapped row exists
- Exemption                 # only when coverage is below 80%
- Boundary notes

## The inventory

| # | Use case | Eval |
|---|---|---|
| 1 | <distinct behavior-level request or boundary case> | eval 1 |
| 2 | <a case exercised by two evals> | eval 2; eval 3 |
| 3 | <a primary case with no current eval> | *(none — dated gap below)* |

## Coverage math

2 mapped use cases / 3 total use cases = 66.67% inventory coverage by mapping.

## Known gaps (dated)

- 2026-12-31 — use case 3: <the missing behavior and the evidence that no current eval covers it>.

## Exemption

- Date: 2026-12-31
- Use cases: 3
- Reason: <why the current evals do not cover the row and why a new eval is outside this sweep>.
- Review: 2027-03-01

## Boundary notes

- <sibling routing or explicit non-use-case, grounded in SKILL.md>.
```

## Mechanical rules

- `SKILL.md` contains at least one Markdown link whose target is exactly
  `references/use-cases.md`. The link is additive; no description, trigger,
  workflow, or boundary prose is rewritten.
- The table uses the exact three-column header `| # | Use case | Eval |`, one
  or more rows, sequential integer `#` values starting at 1, non-empty
  use-case text, and a non-empty Eval cell. A row is mapped when its Eval
  cell names at least one `eval <id>`; multiple evals still count as one
  mapped row. An eval may map to multiple rows only when its prompt and
  assertions exercise each row.
- Every referenced eval ID exists in that skill's `evals/evals.json`. Evals
  need not all be referenced: harness-only carriers such as
  `authoring-skills` eval 4 are not user use cases.
- An unmapped row uses the exact `*(none — dated gap below)*` marker. Every
  unmapped row has a matching ISO-dated bullet under `## Known gaps (dated)`
  naming `use case N`. A dated gap does not waive the 80% threshold by itself.
- Coverage is `mapped use-case rows / total use-case rows`, not
  `eval count / use-case count`. The parser computes the ratio from the table
  and checks the written `M`, `N`, and two-decimal `P` in
  `M mapped use cases / N total use cases = P% inventory coverage by mapping.`
- A mapping to an eval with `"deferred": true` includes the word `deferred`
  in that Eval cell. Deferred evals count as structural mappings, never as
  evidence of execution or a passing result.
- `## Boundary notes` is present and non-empty. Primary skill use cases must
  remain in the table; boundary notes are not a place to hide uncovered
  cases or tune the denominator.

## Coverage math

The threshold comparison uses exact integer arithmetic: `M * 5 >= N * 4`.
Thus 4/5 and 6/7 pass (80.00%, 85.71%); 2/3 does not (66.67%).

## Deferred mappings

Write `eval 2 (deferred)` when that eval carries `"deferred": true`. The label
says the mapping is structural, not proof of a run or a pass.

## Dated gaps and exemptions

- Below 80%, `## Exemption` is required. Its `Date` and `Review` are valid ISO
  dates, `Review` is not earlier than `Date`, `Reason` is non-empty, and
  `Use cases` lists exactly the unmapped row numbers.
- An exemption waives only the coverage threshold; it never waives the file,
  link, table, eval-ID, coverage-math, or dated-gap checks.
- At or above 80%, `## Exemption` is absent so a stale waiver cannot survive
  improved coverage.
- For this sweep, exemption review dates default to the next quarterly ALM
  review, 2027-03-01.

## Valid example

A five-row inventory with four mapped rows, one unmapped row, a dated gap,
and no exemption is 4/5 = 80.00% and passes. A three-row inventory with two
mapped rows, one unmapped row, a dated gap, and an exact exemption listing
row 3 is 2/3 = 66.67% and passes.

## Invalid examples

- `Unknown eval ID`: a row says `eval 99` but `evals/evals.json` has no 99.
- `Non-sequential rows`: rows numbered 1 and 3.
- `Coverage statement mismatch`: the table has 2 mapped rows / 2 total rows
  but the sentence says `50.00%`.
- `Unmapped without a dated gap`: marker present, no dated bullet under
  `## Known gaps (dated)`.
- `Missing boundary notes`: no `## Boundary notes` section, or an empty one.
- `Below 80% without exemption`, or an exemption whose `Use cases` is partial
  or stale after coverage improves.
- `Deferred unlabeled`: `eval 1` for an eval carrying `"deferred": true`.

## Validator command

```bash
python3 skills/authoring-skills/scripts/validate_skill.py <path-to-skill-dir>
python3 skills/authoring-skills/scripts/validate_skill.py --all
python3 skills/authoring-skills/scripts/test_use_case_inventories.py
```
