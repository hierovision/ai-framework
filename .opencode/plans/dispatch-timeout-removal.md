---
slug: dispatch-timeout-removal
title: Remove implicit wall-clock dispatch kills
status: approved
created: 2026-12-18
revised: 2026-12-18
---

# Plan: dispatch-timeout-removal

## Goal / Approach

**Goal:** Legitimate run-vehicle work continues until natural process exit unless an operator explicitly opts into a hard timeout, while the existing supervision surface remains responsible for detecting and escalating unhealthy runs. **Approach:** Stop deriving a dispatcher timeout from the gate's `--minutes` estimate and remove every shipped profile timeout. Resolve the dispatcher bound in this exact precedence order: an explicitly supplied CLI `--timeout` value (including `0`) wins; otherwise an explicitly configured custom-profile `timeout` applies; otherwise the value is `None` (unbounded). Normalize `None` and `0` to no deadline, reserve positive integers for the existing process-group kill/exit-4 path, and reject negative values before launch. Keep the gate JSON schema and `minutes` field unchanged, make help/log text truthful, and correct the supervision contract without changing supervisor code or their separate budgets.

## Acceptance Criteria

1. **The gate never converts its estimate into a kill.** For a run-vehicle decision with `--minutes 30`, the emitted command contains no `--timeout` (and therefore no derived `1800`), while the decision and stored record still contain `minutes: 30`, retain the exact existing JSON key set, and still use expected duration over two minutes as a run-vehicle reason. The existing ≤2-minute subagent boundary cases remain green — asserted by new/updated cases in `python3 scripts/test_delegation_gate.py`.
2. **An ordinary dispatch is unbounded and exits naturally.** Every concrete profile loaded from `scripts/dispatch-profiles.json` omits the `timeout` key; resolving no CLI timeout against the shipped/default/`none` profiles yields `None`; and a hermetic paced dispatch invoked without `--timeout` runs to its natural `DONE ok`, exit 0, and `outcome=success`, with no timeout detail. Its dispatch line renders `timeout=unbounded`, never `timeout=Nones` or a numeric fallback — asserted by new default-resolution and no-`--timeout` integration tests in `python3 scripts/test_dispatch_agent.py`.
3. **Timeout precedence and sentinels are deterministic.** Table-driven coverage proves: CLI positive seconds override a positive custom-profile value; with no CLI value, a positive custom-profile value applies; with neither, the result is unbounded; `0` at either level means unbounded; and CLI `--timeout 0` overrides a positive custom-profile value. A negative CLI or resolved profile value is a usage error (exit 2) before any opencode session/result/run-log record is created — asserted by `python3 scripts/test_dispatch_agent.py`.
4. **The explicit hard bound is unchanged where it matters.** A sleeping stub dispatched with `--timeout 1` is process-group killed in under 15 seconds, returns exactly exit 4, records `outcome=error`, emits one `BLOCKED` heartbeat line, and reports detail containing both `timeout after 1s` and `process group killed`. The existing shared-server timeout case still verifies interrupt plus active-session confirmation and exit 4 — asserted by `python3 scripts/test_dispatch_agent.py` without weakening its current assertions.
5. **Operator-facing CLI text describes the new contract.** `dispatch_agent.py --help` states that no CLI/profile timeout means unbounded, positive seconds opt into the kill, and `0` disables the bound; it contains no `default 600` wording. The dispatch module docstring limits exit 4 to an explicit/resolved opt-in timeout, and the gate module docstring plus `--minutes` help describe duration as vehicle/audit metadata rather than a kill input. Static/help assertions in `python3 scripts/test_dispatch_agent.py` and `python3 scripts/test_delegation_gate.py` verify this text.
6. **The written supervision contract matches actual authority.** `reference/agent-teams.md` no longer lists timeout among gate-emitted flags and says `--minutes` is only an estimate; `reference/subagent-supervision.md` says the dispatcher has no default wall-clock kill and an explicit positive `--timeout` is opt-in. It retains the distinct roles: `watch_agent.py` reports STALLED/DEAD/BLOCKING WAIT/LOOP; `session_guard.py` surfaces `kill-child` and aborts only under its documented authority; `observe_completion.py` classifies liveness/child evidence and delivers/defers wakes but does not kill the child. The RM-054 wave budget remains separately described as default 45 minutes from the watermark, with 0 disabling it. Extended reference assertions in `python3 scripts/test_dispatch_agent.py` reject the stale “already bounded by `dispatch_agent.py --timeout`” claim, and `python3 scripts/check_v2_surfaces.py` exits 0.
7. **Separate supervision and eval deadlines are untouched.** The implementation diff contains no changes to `scripts/watch_agent.py`, `scripts/session_guard.py`, `scripts/observe_completion.py`, their tests, or eval-harness timeout policy; the existing watchdog, session-guard, completion-observer, and scratch-cleanup suites all pass. Verify with the corresponding commands below and `git diff --quiet main -- <those paths>` exiting 0.

## Files to Modify

- `scripts/delegation_gate.py` — remove minutes-to-seconds conversion and `--timeout` emission (plus the now-unused `math` import); retain `--minutes` for vehicle selection/reasons/record; update the emitted-flag docstring and estimate help.
- `scripts/dispatch_agent.py` — remove the 600-second fallback; implement the stated CLI > optional custom-profile > unbounded resolution and validation; pass `None` through as a natural-exit wait; preserve positive-timeout kill/interrupt/exit-4 behavior; correct module docstring, argument help, and dispatch log rendering.
- `scripts/dispatch-profiles.json` — remove all eight shipped `timeout: 600` fields from `default`, `architect`, `reviewer`, `council`, `planner`, `implementer`, `test`, and `meta-loop`; update the profile comment to describe only the optional explicit custom-profile override; leave grants, aliases, and worktree settings unchanged.
- `scripts/test_delegation_gate.py` — remove `--timeout` from `REQUIRED_RUN_FLAGS`; add explicit absence/regression coverage at 30 minutes; retain exact JSON-shape, record-parity, vehicle-reason, and subagent-boundary assertions.
- `scripts/test_dispatch_agent.py` — allow the hermetic helper to omit `--timeout`; add default/profile/precedence/sentinel/help/log/natural-exit coverage; strengthen the explicit-timeout test to require exit 4 and truthful deadline detail; extend reference-contract assertions without changing unrelated checks.
- `reference/agent-teams.md` — correct the Vehicle gate's emitted-flag list and explain that `--minutes` is an estimate only, no dispatcher timeout is implicit, and explicit `--timeout` remains available.
- `reference/subagent-supervision.md` — document the unbounded dispatcher default and opt-in bound near the run-vehicle flags; replace §5's timeout-bounded-child claim with the actual watchdog/guard/observer detection, escalation, and authority boundaries while leaving RM-054 semantics intact.

## Scope

- **Included**
  - Gate command generation, dispatcher timeout resolution/wait behavior, shipped profile cleanup, and truthful CLI/log/module text.
  - Backward-compatible support for an explicitly configured positive custom-profile `timeout`; CLI `--timeout` remains the highest-precedence opt-in bound.
  - Focused hermetic regression coverage for absence of implicit timeouts, natural exit, precedence/sentinels, explicit kill/exit 4, and the two supervision reference pages.
  - Documentation of what bounds a run-vehicle child now: natural exit by default, supervision detection/escalation, owner/guard authority, or an explicit opt-in timeout.
- **Excluded**
  - `session_guard.py --budget-minutes` semantics: the separately approved RM-054 wave-level runaway guard stays at default 45 minutes measured from the watermark, with 0 disabling it; no guard patterns, thresholds, kill authority, or tests change.
  - `observe_completion.py`'s 300-second wake-delivery retry deadline (and its delivery subprocess bound): these govern notification delivery, not child lifetime.
  - Eval-harness per-eval timeouts owned by `run_behavioral_eval.py`, including the separate `timeout: 600` eval policy and its documentation.
  - New supervision patterns or changes to watchdog stall/generation/call/loop thresholds.
  - Model routing, delegation role/lane rules, permission grants, worktree behavior, result-marker contracts, and the ≤2-minute in-session subagent vehicle boundary.
  - Removal of `--minutes`; it remains required by the gate and retains its vehicle-selection and audit-record roles.
  - The pending `weekly-eval-recovery` plan and any roadmap/status/detail updates.

## Schema / Type Impacts

No database, migration, or generated-type impact. The shipped `dispatch-profiles.json` instances lose their implicit `timeout` properties; the loader remains compatible with an optional explicit custom-profile `timeout`, with no new profile schema or generated type. The gate JSON schema is unchanged: `minutes` remains numeric and the exact existing key set remains stable, while only the emitted `command` string loses `--timeout`. The dispatcher CLI keeps `--timeout` as an integer option with new unbounded-default/`0` semantics; the run-log record schema gains no timeout field.

## Verification

- `python3 scripts/test_delegation_gate.py`
- `python3 scripts/test_dispatch_agent.py`
- `python3 scripts/test_watch_agent.py`
- `python3 scripts/test_session_guard.py`
- `python3 scripts/test_observe_completion.py`
- `python3 scripts/test_scratch_cleanup.py`
- `python3 scripts/check_v2_surfaces.py`
- `python3 -m json.tool scripts/dispatch-profiles.json > /dev/null`
- `git diff --quiet main -- scripts/watch_agent.py scripts/session_guard.py scripts/observe_completion.py scripts/test_watch_agent.py scripts/test_session_guard.py scripts/test_observe_completion.py skills/authoring-skills/SKILL.md skills/authoring-skills/scripts/run_behavioral_eval.py skills/authoring-skills/scripts/test_runner.py reference/per-change-eval-sla.md reference/opencode-integration.md`
- `git diff --check`

## Open Questions

1. **What sentinel means “no timeout”?** Proposed default: absent/`None` and explicit `0` both mean unbounded; a positive integer opts into the existing bound; a negative CLI or profile value exits 2 before launch. This gives callers an explicit way to override a legacy/custom positive profile with `--timeout 0`. The ACs assume this default.
2. **How should the dispatch log render an unset timeout?** Proposed default: always emit one truthful field — `timeout=unbounded` when disabled and `timeout=<N>s` when enabled — rather than omitting the field or printing `Nones`, so the absence of a kill is directly auditable.
3. **Should the gate JSON record change?** Proposed default: no. Preserve its exact key set and numeric `minutes`; add no `timeout` field. Only the generated command changes.
4. **Which stack-specific planning guidance applies?** No bundled stack reference targets these standard-library Python CLIs. Proposed default: follow the repository's existing stdlib and hermetic-test conventions, with no new dependency or generated artifact.

## History

- 2026-12-18 — Owner directive (verbatim): “why would we have an arbitrary 1800s timeout? remove that. we watch for thrashing, hangs, etc. and allow real work to continue”. Drafted after tracing the 30-minute gate estimate to `--timeout 1800` and independently confirming the dispatcher/profile 600-second fallback; the design removes both implicit kill paths while preserving explicit timeout behavior.
- 2026-12-18 — `council-ux consult skipped — no user-facing UI surface`.
- 2026-12-18 — Test-contract rationale: `--timeout` must leave `REQUIRED_RUN_FLAGS` because the gate no longer emits it; research found no existing assertion of the 600-second default, so new tests pin the unbounded contract rather than migrating such an assertion. Explicit-timeout coverage is strengthened to exit 4, and unrelated assertions are retained.
- 2026-12-18 — Owner approved the plan (defaults accepted: absent/`0` = unbounded, negative = exit 2, `timeout=unbounded` rendering, gate JSON unchanged); status draft → approved.
- 2026-12-18 — Implementer pass complete. Implemented the 7 ACs in the plan's Files to Modify only: gate no longer converts `--minutes` to `--timeout`; dispatcher resolves CLI > custom-profile > unbounded (`None`/`0` unbounded, negative exit 2 before any detach/launch/record) and renders `timeout=unbounded`; all eight shipped profiles dropped `timeout`; CLI/docstring/reference text corrected. Mechanical deviations: none. RED evidence (pre-implementation assertions failing for missing/wrong behaviour): `.scratch/delegation/dispatch-timeout-removal-red.log`. GREEN evidence (all plan Verification commands exit 0): `.scratch/delegation/dispatch-timeout-removal-green.log`. Step 8 runtime UI validation skipped — no user-facing UI surface (`council-ux consult skipped`). Coverage gate: AC tests stayed at their best-guess CLI/integration layers; no high-value gap found beyond the AC set. Plan retired before merge per AGENTS.md rule 4 (net branch diff adds no plan file).
