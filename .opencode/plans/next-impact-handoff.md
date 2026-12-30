# Handoff — the next biggest-impact productivity effort (2026-12-29)

Working artifact (AGENTS.md rule 4). A fresh session picks this up: re-rank the
backlog if warranted, pick ONE item, and take it through
`designing-architecture` to an owner-approved plan (then
`implementing-features`). This is the brief, not the plan.

## The ask (owner, verbatim)

> "merge it, then in the same spirit identify the next effort that will make
> the biggest impact to productivity" — 2026-12-29

Continues the 2026-12-14 framing: "what is the next item on our roadmap that
will objectively have the biggest impact on capability ... parallel execution
coordinated like a real engineering team, each role broken down and mapped to
individual skills, all of which proven with evidence and with the 'vibes'
removed. Prudence, effectiveness, and sensibility built in."

## What "productivity" means here (the lens for the choice)

- **Parallel work survives.** An orchestrator runs concurrent workers over the
  role cast (architect, implementer, test-writer, reviewer, council-*, …) with
  real coordination — worktrees, supervision, wake/association, merge
  ownership — and that coordination survives a session/host restart instead of
  stranding in-flight waves.
- **No work is re-done or re-discovered.** Follow-ups, defects, and decisions
  survive plan close; an interrupted wave is classified once, not guessed.
- **Right-sized process.** Planning depth and human-gate frequency match the
  task; a trivial change is not forced through the full loop.
- **Evidence, not vibes.** Every claim has a concrete verifier or a measured
  drill; no average hides a regression; never weaken the net (AGENTS rule 5).
- **Bounded cost.** Fail-closed defaults, cost-aware routing, and explicit
  spend awareness stay in place.

## State at handoff (2026-12-29)

- `main` = `347636f`; working tree clean; `.opencode/plans/` empty (the
  2026-12-16 handoff was retired at
  [PR #249](https://github.com/hierovision/ai-framework/pull/249)).
- `docs/ROADMAP.md`: last triaged **2026-12-28**; **Now 18 / Next 4 / Later 14**;
  **36 open / 50 done of 86**; rubric impact × urgency.
- Delivered since the 2026-12-16 handoff (all closed):
  - **RM-054** — session-guard multi-wave scope + V2 2.4.2 normalized storage
    ([PR #233](https://github.com/hierovision/ai-framework/pull/233), 2026-12-17)
  - **dispatch-timeout-removal** — implicit wall-clock dispatch kills removed
    ([PR #234](https://github.com/hierovision/ai-framework/pull/234))
  - **weekly-eval-recovery** — multi-eval provider fallback + timeout partial
    stdout ([PR #235](https://github.com/hierovision/ai-framework/pull/235));
    AC5 satisfied 2026-12-28 — scheduled run
    [52276311530](https://github.com/hierovision/ai-framework/actions/runs/52276311530):
    26/26 final PASS, 0 terminal infra, 0 quarantine flips, 10.8 min
  - **RM-085** — fallback-lane content failure
    ([PR #244](https://github.com/hierovision/ai-framework/pull/244),
    [PR #245](https://github.com/hierovision/ai-framework/pull/245); incl.
    runner `provider.no-route` classification), closed 2026-12-24
  - **validating-ui-journey-defer** — checked journey required before UI
    deferral ([PR #243](https://github.com/hierovision/ai-framework/pull/243))
  - **RM-086** — delegation sidebar metrics
    ([PR #237](https://github.com/hierovision/ai-framework/pull/237),
    [PR #238](https://github.com/hierovision/ai-framework/pull/238),
    [PR #246](https://github.com/hierovision/ai-framework/pull/246)), closed
    2026-12-27
  - **ALM sitting 2026-12-28**
    ([PR #248](https://github.com/hierovision/ai-framework/pull/248)) —
    RM-011/RM-040 closed; prune RM-017/RM-018/RM-019; RM-042 narrowed to the
    consumer-checker tests; RM-065/066/083/084 confirmed `open`.
- What changed in the harness / supervision surface (use it; do not re-fix):
  - session-guard supervision and budget are wave-scoped by an immutable
    watermark (RM-054); dispatches no longer die on an implicit wall clock
    (#234);
  - weekly evals are green again (AC5 above); `provider.no-route` is now a
    model-resolution-class fallback trigger in the runner;
  - the TUI sidebar keeps elapsed/quiet inside the 64-character line (RM-086);
  - validating-ui may defer only the real-browser step, never journey
    authoring (PR #243).
- Residuals / notes: `RM-020`'s Blocked-by (`RM-018`) closed 2026-12-28 — a
  refresh candidate; `RM-008` / `RM-060` triggers have not fired; `RM-061`'s
  derived trigger fires with the RM-034 plan-format pass.

## What the next session does

1. **Re-rank first (light — the board is fresh from 2026-12-28).** Refresh the
   rows the 12-17 → 12-28 deliveries moved (e.g. RM-020's blocker closed);
   obey the roadmap contract (13-column schema, no ACs in rows, counters
   consistent, `python3 scripts/check_roadmap_verbatim.py` exit 0).
2. **Pick ONE item** by the productivity lens above. One evidence line per
   shortlisted candidate (what is missing; how it would be proven).
3. **Plan it** — `designing-architecture` → `.opencode/plans/<slug>.md`
   (ACs with concrete verifiers, Files to Modify, Scope, Verification, Open
   Questions, History); stop for the owner's approval.
4. **Implement** — `implementing-features` → branch, red-first, Verification
   green, PR; owner merges.
5. **Close the loop** — same-PR roadmap closure (AGENTS rule 6); **delete** the
   plan file before merge (rule 4).

## Shortlist — Now (18), as the 2026-12-28 board stands

- 6: RM-027 (session defect capture), RM-028 (plan-close follow-up ingestion),
  RM-042 (model-policy consumer-checker tests), RM-066 (roadmap contract
  coherence).
- 4: RM-034, RM-036, RM-037, RM-038, RM-043, RM-044, RM-051, RM-065, RM-072,
  RM-080, RM-083.
- 2: RM-035, RM-081, RM-084.

## Shortlist — Next (4) / Later (14)

- Next: RM-062 (4) restart-recovery for detached dispatches + durability
  ceiling; RM-020 (2); RM-030 (2) per-skill use-case inventories; RM-049 (2).
- Later: RM-008 (3), RM-055 (3); RM-006, RM-007, RM-009, RM-010, RM-012,
  RM-013, RM-015, RM-029, RM-060, RM-061, RM-063, RM-064 (2).

## Working read (2026-12-29; the re-rank decides)

The rows that speak most directly to the productivity lens:

- **RM-062 — Restart-recovery for detached dispatches + stated durability
  ceiling.** A wave in flight when the orchestrator restarts is orphaned: its
  wake target is gone (`WAKE_DEFERRED reason=no-attach-target`), the files
  persist, and nothing re-drives the run. Deliverable: a reconciliation sweep
  at session/orchestrator start (or on demand) over the durable surface
  (heartbeats, worktrees, run log, session DB) that classifies every detached
  dispatch **completed-but-unlanded / interrupted / dead** and surfaces it for
  land-or-resume, plus the stated ceiling in
  `reference/subagent-supervision.md` and a small ADR. Objective proof: a
  restart drill; no external engine (file-based, plan §8). **Top pick.**
- **RM-044 — Run-vehicle/supervision hardening.** Three observed defects: the
  heartbeat timestamp format is not pinned to the watchdog's UTC-Z `HB_RE`
  shape (live smoke lines parsed `RAW`); heartbeat injection against a
  bash-`ask` persona ends the turn on a `date` auto-reject; an empty final
  result without `--contract` is still recorded `success`. Small, concrete,
  same family as RM-054 — a good scoped pass.
- **RM-030 — Per-skill use-case inventories.** 24 of 29 skills carry no ≥80%
  eval-mapped inventory (5 do: auditing-supply-chain,
  handling-security-incidents, modeling-threats, reviewing-security,
  sourcing-external-skills). The role → skill → evidence map made complete.
- **RM-036 — implementing-features Step 11 vs git-workflow push/PR contract.**
  The skill still says "do not commit/push/merge or open a PR unless the user
  asks" while git-workflow makes push + PR part of the pass; implement passes
  end local-only.
- **RM-028 / RM-027 — follow-up ingestion and session defect capture.**
  Follow-ups live only in the plan artifact and are lost on cleanup (five lost
  in marvin-slack); defect capture depends on recall.
- **RM-061 — Design-entry process sizing.** Plans state depth + gate frequency
  explicitly; a trivial change is not forced through the full loop (derived
  trigger: fires with the RM-034 plan-format pass).
- **RM-060 — Context-lifecycle protocol.** Phase-boundary continuation +
  pointer-based returns; trigger not fired (first compaction-divergent
  dispatch).
- **RM-072 — Delegation observer milestone noise.** Coalesce routine
  milestones into one strip row per delegate (15+ no-value lines in a
  two-subagent session); attention and terminal stay visible.

## Why RM-062 (the recommendation)

RM-054, the timeout removal, and weekly-eval-recovery closed the *during-run*
half of parallel-execution reliability. The remaining discontinuity is
*after* the run's orchestrator is gone: detached waves have no durable
recovery path. The change is bounded and objectively verifiable (a restart
drill classifying in-flight dispatches, plus the ceiling paragraph and a
small ADR), it was the first entry of the 2026-12-16 working read, and it is
the only still-open member of that capability family. This session ran 20
run-vehicle dispatches across 13 days — the exposure is real even though the
trigger is proactive (owner call 2026-10-16).

## Operating notes for the run

- Cost/quota: `curator` / `triager` is `opencode-go/deepseek-v4.1-flash`;
  30-day local list-price-equivalent at 2026-12-28 ≈ $72.52 (kimi-k3.1-pro
  90.4%, gemini-4-argon 7.4%, deepseek-v4.1-flash 1.9%);
  `python3 scripts/model_cost_window.py` (rolling 5 h; `--warn-usd 5`, exit 2
  over) around heavy Go usage; quota windows checkpoint with `--resume-queue`
  (RM-079).
- Delegation: `python3 scripts/delegation_gate.py --agent <name> --minutes N …`
  picks the vehicle (run-vehicle + `--detach` for workers); observer/wake
  paths are fixed (PR #229); the session guard is wave-scoped (RM-054).
- Eval runs need unprivileged user namespaces (`unshare --user
  --map-root-user --mount`); unavailable → `eval isolation unavailable` (fail
  closed). CI carries the Ubuntu 24.04 sysctl step.
- Do not re-open closed rows; the board is current (last triaged 2026-12-28).
- Scratch in `.scratch/`; plans in `.opencode/plans/`; delete on retirement.

## Receiver

- **curator** (this session's successor): decide re-rank vs direct pick; load
  `triaging-requirements` if re-ranking; then route the chosen item to
  `designing-architecture` (architect) → plan → owner approval → `implementer`.
- **Owner**: approves the pick (and the plan), then merges.
