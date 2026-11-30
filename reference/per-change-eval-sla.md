# Per-change eval SLA + quota guardrail (RM-003 AC8, AC11)

SLA and cost model for the Layer 3 per-change eval workflow
(`.github/workflows/eval-per-change.yml`). Pass 4 re-derives the math from the
**measured ~100s per fresh-agent eval** (first live per-change run, PR #23,
run 35392700424 — 12 evals exceeded the old 20 min ceiling); the prior 30s/eval
figure was imaginary and is superseded.

## Contents

- SLA budget
- Selection and `--limit`
- Matrix execution
- Stall headroom
- Quota model
- Probe → extrapolate (measure small, project the suite)
- Guardrail
- Three-layer cost
- Concurrency evidence
- Trade-offs

## SLA budget

Marker-selected math: a skill change runs that skill's one `default` canary
(fallback: first eval in file order); a harness change runs the fixed six-core
set. Stalls add up to **2×240s worst case per eval** (one 240s stall + one
bounded retry).

| Scenario | Max skills | Max evals | Target wall time | Job timeout |
|---|---|---|---|---|
| Single skill change | 1 | 1 | ~2 min | <= 5 min | 20 min |
| Two skill changes | 2 | 2 | ~3-4 min | <= 12 min | 20 min |
| Harness change (repo-root `scripts/`, `.github/workflows/`) | 6 (core set) | <= 6 | ~10-11 min | <= 12 min | 20 min |
| Docs-only / non-evaluable | 0 | 0 | ~0s | n/a | exits early |

The workflow keeps a single static `timeout-minutes: 20` for the matrix. The
CI summary reports elapsed against the scenario target:
`Per-change eval: 5m 12s, target <=12m / ceiling 20m`.

## Selection and `--limit`

The workflow selects the eval set deterministically via the runner's two-tier
marker flags:

- skill change: `--default --skill <skill>` (that skill's `"default": true`
  canary; fallback = first eval in file order).
- harness change: `--core --skill <skill>` for each of the fixed six core
  skills (their `"core": true` default evals).

Both selected paths **ignore `--limit`**; `--limit` is retained for manual
sharding only. There is no relevance list and no alphabetical fallback — a
harness change is the fixed six-core set.

## Matrix execution

Selected evals run as a **one-eval-per-job matrix** (`strategy.matrix.include`
from the plan job's selection JSON) with:

- `fail-fast: false` **during the shakedown phase** (2026-09-21: one run reports
  all legs' results instead of one red per run); flip to `true` after two
  consecutive fully-green CI runs — tracked follow-up. When enabled, a red eval
  cancels in-flight siblings and surfaces in
  **2-3 min**.
- `max-parallel` configurable via the repository variable
  `EVAL_MAX_PARALLEL` (default **3**; raise only after a clean live CI run).

The aggregation/report job runs `needs: [evals]` + `if: always()`, so the
eval-report and coverage-gap artifacts plus SLA reporting survive a red leg.
Each matrix leg uploads its `logs/` as `eval-logs-<skill>`; the report job
downloads them (`merge-multiple: true`) and aggregates.

## Stall headroom

Every `opencode` invocation is bounded by `BEVAL_TIMEOUT_SECONDS` (default
240s) with a process-group kill and a synthetic transient failure (AC9). A
stalled eval therefore costs at most 2×240s before it is classified; the 20 min
job ceiling absorbs a stall on the small selected set.

## Quota model

`scripts/eval-report.py quota-projection` writes `quota-projection.json`
(also uploaded by the weekly workflow). The generated artifact is the sole home
of current values: this reference defines the model, not a snapshot of them.

- `weekly_run_min` = included evals selected at run time × measured per-eval
  minutes (`WEEKLY_MIN_PER_EVAL`).
- `weekly_min_used` = `weekly_run_min` × weekly runs per month.
- `per_change_run_min` = measured blended time for selected per-change evals.
- `per_change_min_used` = `per_change_run_min` × assumed PR volume.
- `projected_monthly` = the sum of the two monthly buckets, compared with the
  guardrail below.

Do not copy the selected-eval total into this document. The manifests and
runner are authoritative and may change independently.

## Probe → extrapolate (measure small, project the suite)

Never size a suite by running the suite — that spends the allowance to learn a
number a probe can estimate (RM-021, 2026-09-29). The loop:

1. **Probe small.** One eval, or one model call, on the candidate lane.
2. **Every run self-measures.** The runner writes `tokens_in`, `tokens_out`,
   and `duration_ms` (from the stream's `step-finish` events) into every eval
   record — they were `null` before 2026-09-29, so no run could answer "what
   does this cost?". Evidence now accumulates for free as a by-product.
3. **Project, with confidence stated.**
   `python3 scripts/eval-report.py suite-projection --logs-dir logs/ --evals N
   --model <id> [--price-in X --price-out Y]` returns the per-eval means and
   the projected tokens / wall-minutes / cost for N evals, labelled
   `low (n<5) | medium (n<20) | high (n>=20)`. Infra deaths (`outcome=error`,
   ~2 s) are excluded — they would understate a real run.
4. **Re-measure as runs happen.** The first real run of the chosen lane adds
   samples and sharpens the projection; sizing improves every time anything
   runs, with no separate measurement pass.

A projection off one probe is an estimate, not a result — label it so.

**Measured evidence — Go eval lane (2026-09-29).** A full sharded run on
`opencode-go/deepseek-v4.1-flash` measured **59 min run wall** (slowest shard
~58 min), **4.68 M in / 0.33 M out tokens**, and **~$1.8**
allowance-equivalent. Depth policy (user directive 2026-09-29): **weekly =
default per skill; monthly = full included suite**. The lane model is
`opencode-go/deepseek-v4.1-flash`: `gpt-6-luna` probed well (34 s / 168 s) but
failed all three CI canaries of `designing-architecture#1` (premature stops → dead
sessions), and `mimo-v2.6-flash` measured 2× slower — both rejected. Reduced
depth supplies the saving, not a cheaper model. **Cost is measured, not
estimated** — the runner records provider-reported `cost` per eval, so
`suite-projection` reports `cost_basis: measured …` and no price table is
needed.

## Guardrail

The per-change workflow reads `quota-projection.json` at start and fails fast
when `projected_monthly > 1800` (90% of GitHub Free's 2,000 min/month cap):

```
Quota guardrail: projected monthly minutes <n> would exceed 1800
```

The 1,800 limit is the 90% guardrail; the absolute cap is 2,000.

## Three-layer cost

| Layer | Where | CI minutes | Local time |
|---|---|---|---|
| 1. Pre-commit hook | developer machine | 0 | ~14s/commit |
| 2. Advisory pre-push | developer machine (opt-in) | 0 | ~30-60s/push |
| 3. Per-change PR check | GitHub Actions | ~2-11 min/PR (marker-selected) | n/a |
| Weekly full suite | GitHub Actions | Derived from the selected suite and measured per-eval time | n/a |

## Concurrency evidence

The 2026-09-19 6-parallel free-tier eval-session probe completed with **zero
429/rejections** — the matrix premise holds. `max-parallel` starts at 3 and is
raised only after a clean live CI run.

**Gateway caveat (2026-09-19)**: four model families stalled simultaneously
while the direct-key deepseek lane answered clean in 2.6s, so the stall lives
in the shared gateway, not any model. The stall machinery (AC9) is the correct
CI response; eval-model A/B is unanswerable mid-window and is out of scope.

## Trade-offs

- Layer 1 and Layer 2 shift latency to the developer machine to save CI
  minutes; both are advisory and bypassable.
- Layer 3 is the enforcement gate and cannot be bypassed (unlike `git commit
  --no-verify`).
- Per-change is a fast high-signal tripwire, not a shallow copy of the weekly
  gate: non-default evals only ever ran weekly, so their regression window is
  unchanged from RM-002. Skills without a `default` marker are surfaced in
  `coverage-gaps.no_default_marker` and fall back to their first eval.
- **Budget review:** evaluate the weekly ceiling against the runner's current
  selection and latest measured per-eval time. If the projection exceeds the
  budget, re-baseline it from current evidence or shard the suite; do not carry
  a historical included-eval total forward as though it were current. The
  workflow's wall-time budget remains the green-run contract.
