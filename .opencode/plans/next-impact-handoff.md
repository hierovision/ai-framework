# Handoff — the next biggest-impact roadmap item (2026-12-16)

Working artifact (AGENTS.md rule 4). A fresh session picks this up: re-rank the
backlog if warranted, pick ONE item, and take it through
`designing-architecture` to an owner-approved plan (then
`implementing-features`). This is the brief, not the plan.

## The ask (owner, verbatim)

> "what is the next item on our roadmap that will objectively have the biggest
> impact on capability. I'm talking parallel execution coordinated like a real
> engineering team, each role broken down and mapped to individual skills, all
> of which proven with evidence and with the 'vibes' removed. Prudence,
> effectiveness, and sensibility built in." — 2026-12-14
>
> "we need to identify and plan the next item that will make the biggest
> impact. it may be worth a re-ranking of the roadmap backlog first, I'll defer
> to your judgment" — 2026-12-16

## What "capability" means here (the lens for the choice)

- **Parallel execution coordinated like a real engineering team** — an
  orchestrator runs concurrent workers over the role cast (`architect`,
  `implementer`, `test-writer`, `reviewer`, `council-*`, …) with real
  coordination: worktrees, supervision, wake/association, merge ownership.
- **Each role broken down and mapped to individual skills** — roles ↔ skills ↔
  evidence are explicit and complete; no skill hides behind indirection.
- **Proven with evidence, vibes removed** — every claim has a concrete verifier
  or a measured drill; model-quality claims need semantic review where typed
  assertions are insufficient; no average hides a regression.
- **Prudence, effectiveness, sensibility** — bounded autonomy, cost-aware
  routing, fail-closed defaults, never weaken the net (AGENTS rule 5).

## State at handoff (2026-12-16)

- `main` = `a9d26e3`; working tree clean; no other `.opencode/plans/` files.
- `docs/ROADMAP.md`: last triaged **2026-11-29**; **Now 19 / Next 7 / Later 14**;
  **40 closed of 78**; rubric impact × urgency.
- Delivered since that triage:
  - **RM-078, RM-016, RM-079** — evidence-integrity bundle
    ([PR #227](https://github.com/hierovision/ai-framework/pull/227)):
    parent-directory fixture roots; sanitized per-run skill staging;
    provider-quota checkpoint/resume.
  - **RM-082** — cost-aware model routing
    ([PR #228](https://github.com/hierovision/ai-framework/pull/228)):
    `reference/model-routing.md` §Cost basis + the >4× cost rule;
    `optimizing-model-routing` cost gate; `scripts/model_cost_window.py`;
    `curator` / `triager` → `opencode-go/deepseek-v4.1-flash` (was
    `gemini-4-argon`: 68.6% of a $7.77 5-hour window, 13.3×/16.7×/33.3×).
  - Follow-ups (no roadmap rows): **delegation-wake-hardening**
    ([PR #229](https://github.com/hierovision/ai-framework/pull/229)) and
    **eval-filesystem-isolation**
    ([PR #230](https://github.com/hierovision/ai-framework/pull/230)).
- What changed in the harness / supervision surface (use it; do not re-fix):
  - Eval evidence: sanitized `XDG_CONFIG_HOME` staging in
    `run_behavioral_eval.py`; `BEVAL_PERSIST_ALL_STREAMS=1`;
    `provider-quota-resume.json` + `--resume-queue` (RM-079); OS-level
    mount-namespace isolation (`sandbox_argv` / `sandbox_check`, fail closed);
    eval manifests unchanged. `Eval per change` CI is green on main (run
    49607589237, incl. the isolation).
  - Model routing: §Cost basis; rolling cost report; mapped-skill canary
    table (9/9 PASS on all three models for the triager skills).
  - Delegation: observer timer refreshes plugin status; `observe_completion`
    attempt-scoped (`current_entries`); `opencode_v2.api_call` uses the
    authenticated `opencode api` CLI when no explicit URL is given;
    default-profile `--delegation-to` dispatches join the shared service.
- Residuals / notes: RM-016's AC4 was amended (installed-layout reads zero; the
  host-checkout shell read is recorded) and the isolation follow-up closes it;
  evidence logs live in `.scratch/{rm-016-live,eval-isolation,cost-aware-routing}/`
  (not committed); overdue dated items RM-011 and RM-040 (dated 2026-11-01)
  sit in Next.

## What the next session does

1. **Re-rank first (recommended — the owner deferred this judgment).** Run
   `triaging-requirements`; the last triage is 2026-11-29 and five deliveries
   have landed since. Time-box it:
   - refresh `Now` / `Next` / `Later` scores and Blocked-by from the current
     state; treat the overdue dated RM-011 / RM-040 as refresh candidates (not
     delivered); check rows made obsolete or unblocked by the 12-14/15 changes
     (e.g. RM-043, RM-044, RM-054, RM-062).
   - obey the roadmap contract (13-column schema, no ACs in rows, counters
     consistent, `python3 scripts/check_roadmap_verbatim.py` exit 0).
2. **Pick ONE item** by the original criterion — the biggest objective
   capability impact under the lens above. Write one evidence line per
   shortlisted candidate (what is missing; how it would be proven).
3. **Plan it** — `designing-architecture` → `.opencode/plans/<slug>.md`
   (ACs with concrete verifiers, Files to Modify, Scope, Verification, Open
   Questions, History); stop for the owner's approval.
4. **Implement** — `implementing-features` → branch, red-first, Verification
   green, PR; owner merges.
5. **Close the loop** — same-PR roadmap closure (AGENTS rule 6); **delete** the
   plan file before merge (rule 4 — the 2026-12-15 session left two plan files
   on disk after merge by mistake and had to remove them).

## Shortlist — Now (19), as the 2026-11-29 triage scored it

- 6: RM-018 (Next.js + Supabase stack reference), RM-019 (council-ux
  empty-result guard), RM-027 (session defect capture), RM-028 (plan-close
  follow-up ingestion), RM-042 (model-policy checker CI), RM-066 (roadmap
  contract coherence).
- 4: RM-034, RM-036, RM-037, RM-038, RM-043, RM-044, RM-051, RM-054, RM-065,
  RM-072, RM-080.
- 2: RM-081, RM-035.

## Shortlist — Next (7) / Later (14)

- Next: RM-011 (6) drift detection + ALM reviews; RM-040 (4) Go Plus
  sustainability review; RM-062 (4) restart-recovery for detached dispatches +
  durability ceiling; RM-017 (2); RM-020 (2); RM-030 (2) per-skill use-case
  inventories; RM-049 (2).
- Later: RM-008 (3) encoded boundary manifest per agent; RM-055 (3); RM-006,
  RM-007, RM-009, RM-010, RM-012, RM-013, RM-015, RM-029, RM-060
  (context-lifecycle), RM-061 (design-entry sizing), RM-063, RM-064 (2).

## Working read (2026-12-16; the re-rank decides)

The rows that speak most directly to the stated spirit, pending the triage
re-score:

- **RM-062** — restart-recovery for detached dispatches + stated durability
  ceiling: parallel waves that survive an orchestrator restart; prudence.
- **RM-054** + **RM-044** — session-guard multi-wave scope / budget default,
  supervision hardening: multi-wave coordination reliability.
- **RM-030** — per-skill use-case inventories (≥80% eval-mapped or exemption):
  the role → skill → evidence map made complete.
- **RM-008** — encoded boundary manifest per agent: each role's
  decide/escalate/never in config.
- **RM-060** — context-lifecycle protocol (phase-boundary continuation,
  pointer returns).
- **RM-043** — routing-eval semantic checks (model-eval evidence quality);
  **RM-066** / **RM-042** — contract/tooling coherence; **RM-012** — a real
  consumer pilot (whole-loop evidence).

## Operating notes for the run

- Cost/quota: `curator` / `triager` is `opencode-go/deepseek-v4.1-flash`;
  check `python3 scripts/model_cost_window.py` (rolling 5h; `--warn-usd 5`,
  exit 2 over) around heavy Go usage; quota windows checkpoint with
  `--resume-queue` (RM-079) — never content failures.
- Delegation: `python3 scripts/delegation_gate.py --agent <name> --minutes N …`
  picks the vehicle (run-vehicle + `--detach` for workers); observer/wake
  paths are fixed (PR #229).
- Eval runs need unprivileged user namespaces (`unshare --user --map-root-user
  --mount`); unavailable → `eval isolation unavailable` (fail closed). CI
  carries the Ubuntu 24.04 sysctl step.
- Do not re-open closed rows (RM-078 / RM-016 / RM-079, RM-082) or the two
  shipped follow-ups (#229 / #230).
- Scratch in `.scratch/`; plans in `.opencode/plans/`; delete on retirement.

## Receiver

- **curator** (this session's successor): decide re-rank vs direct pick; load
  `triaging-requirements` if re-ranking; then route the chosen item to
  `designing-architecture` (architect) → plan → owner approval → `implementer`.
- **Owner**: approves the pick (and the plan), then merges.
