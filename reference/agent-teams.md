# Agent teams — dispatch, lanes, and attribution

The contract for composing the framework's personas as delegated workers from
one orchestrating session: who may dispatch whom, which lane a delegation may
use, how questions travel back, and how every delegation is attributed.
Supervision mechanics live in `reference/subagent-supervision.md`; result
validity in `reference/delegated-result-contract.md`.

## Topology and bounds

- **Orchestrator → worker**: one orchestrating session dispatches workers via
  the Task tool (in-session) or the run-vehicle
  (`scripts/dispatch_agent.py`). Workers do not dispatch beyond the policy
  below.
- **Every delegation is a background handle.** A dispatch returns control
  immediately; the orchestrator keeps taking turns, and progress, questions
  and terminal state arrive through the delegation observer's event-driven
  surface plus the RM-058 terminal wake
  (`reference/subagent-supervision.md` §7). A foreground/blocking delegation,
  or a launch that returns no observable handle, is invalid — the
  `check_v2_surfaces.py` contract test enforces the wording.
- **Depth ≤ 2**: the orchestrator's workers may dispatch their own workers
  (architect → planner), but the chain stops there — a third nesting level is
  forbidden. The leaf side of the permission matrix enforces the stop.
- **Fan-out ≤ 6**: at most six parallel workers per dispatch wave (the council
  precedent: five lenses + chairman). Split larger sets into waves, and keep
  each checkpoint to ≤ ~10 minutes per `reference/subagent-supervision.md` §1.
  In-session subagent consults are limited to ≤2 minutes read-only by the
  Vehicle gate; longer work uses the run-vehicle.
- The only encoded dispatch rule is **leaf hygiene**: the planner, every
  `council-*` lens, and the single-shot roles (`reviewer`, `skill-reviewer`,
  `vision-critic-fast`, `vision-critic-final`) deny `task`, so a single-shot
  agent cannot recurse. Orchestrators and the loop workers (`test-writer`,
  `debugger`, `skill-author`) carry no `subagent` allow-list
  (`reference/opencode-integration.md`).

## Composition

Composition is **judgment-led**: any dispatchable persona may spawn any other
within the bounds above. There is deliberately no per-persona allow-list — a
hard matrix is a design-time guess that forbids exactly the task-driven
composition (an implementer that needs `architect` after a contract-breaking
discovery, a curator that wants a `council` read). Typical compositions are
examples, not gates:

- an orchestrator → any worker (the general case);
- architect → planner or a council lens for design consults;
- implementer → `test-writer` / `debugger` / `council-*` / explore while
  building;
- a verifier that resists → `debugger`, then back to `implementer`;
- UI iteration → `vision-critic-fast` during the fix loop,
  `vision-critic-final` for sign-off;
- meta-loop → `skill-author`, then `skill-reviewer` (the author never grades
  itself);
- curator → architect / planner / implementer to route an item;
- leaves by role: planner, `council-*`, `reviewer`, `skill-reviewer`,
  `vision-critic-fast`, `vision-critic-final`.

The leaf deny is the one mechanically encoded exception.

**Persona fit for the brief.** Bash-restricted personas deny the multi-arg
commands and heartbeat writes external-repo read+draft briefs need —
check the map or a judgment-led lane; consults carry `--contract` (RM-044).

## Vehicle gate

Choose the vehicle mechanically, before dispatching. `scripts/delegation_gate.py`
makes the decision and writes the audit record: run it first, use the vehicle
it returns. No dispatch without the gate's output, and the dispatch line states
`vehicle=...`.

| Situation | Vehicle |
| --- | --- |
| role in `{implementer, reviewer, test-writer, debugger, skill-author, skill-reviewer, vision-critic-fast, vision-critic-final}` | run-vehicle |
| mutating task | run-vehicle |
| expected duration over 2 minutes | run-vehicle |
| any `--external-dir` | run-vehicle |
| live observation | run-vehicle |
| explicit `--request run-vehicle` | run-vehicle |
| short read-only same-cwd consult (2 minutes or less, no external, no live) | subagent, `background=true` |

Pre-dispatch command:

```bash
python3 scripts/delegation_gate.py --agent <name> --minutes <float> \
  [--read-only | --mutating] [--external-dir <path> ...] \
  [--live-observation] [--prompt-file <path>] \
  [--parent-session <ses_...>] [--orchestrator-agent <name>] \
  [--task-label <text>] [--request auto|subagent|run-vehicle]
```

The gate defaults the classification to mutating (fail closed). When it returns
`run-vehicle`, the printed command carries the full detached form (`--detach`,
heartbeat, stream, wake, delegation, and task-label flags) and stable
`.scratch/delegation/` artifact paths. `--minutes` is only an estimate for
vehicle selection and the audit record — no dispatcher timeout is implicit,
and the gate never emits `--timeout`; an explicit positive `--timeout` (CLI or
custom profile) remains available on the dispatcher as an opt-in bound. When
it returns `subagent`, the instruction requires `background=true` and is valid
only for the short
read-only same-cwd consult. A requested `subagent` that violates any rule exits
2 with every reason and prints the run-vehicle command instead. The `--record`
JSON (`.scratch/delegation/<agent>-<UTC>.json`) is the audit trail.

## Lane policy

- A delegation runs on the lane the target's declared `model` resolves to;
  named dispatch honors the target's frontmatter `model`
  (`reference/opencode-integration.md`).
- **In-session Task is available when the parent session is on a
  nested-capable tier — Go, Zen, or the direct-key lane.** Every framework
  persona is Go-bound by default (go-first policy, 2026-10-03 — plan
  go-first-model-bindings), but availability is not the decision: the Vehicle
  gate decides. In-session is the short-consult lane only (read-only, same
  cwd, ≤2 minutes); implementation, review, test, debug, mutating, external,
  or longer work uses the run-vehicle.
- **A nested free-bound subagent is environment-dependent.** CI rejects it
  (`OpenCode's free tier can only be used from within OpenCode` —
  `scripts/ci-lane-overrides.py` keeps the guard for free-bound consumer
  wrappers), and the 2026-10-01 free council died nested locally (RM-017 →
  council bound to Go). A free-bound target is a consumer-repo binding, not
  a framework persona: when the orchestrator is headless or the target is
  free-bound, do not rely on in-session dispatch.
- **Targets outside the nested-capable tiers route through the run-vehicle
  when in-session is not viable**: `python3 scripts/dispatch_agent.py
  --agent <name> --prompt-file <file>` runs a top-level `opencode run`
  session, prints the session id, captures the result, and emits the
  attribution record. `--model <id>` overrides the lane for that call. A
  non-empty result is required with or without `--contract` — an empty final
  result is a failed run; `--contract <name>` adds marker validation on top
  (`reference/delegated-result-contract.md`). Add
  `--stream-out FILE`, `--stream-err FILE`, and `--heartbeat FILE` for live
  visibility (mandatory by contract for runs expected to exceed ~10 min) and
  `--allow-dirs PATH` (repeatable, least privilege) for any brief that
  reaches outside the working directory — see
  `reference/subagent-supervision.md` §Dispatch vehicles.
  `--delegation-to <orchestrator-session-id>` (default: `--wake-to`) adds the
  observer's title marker and, when no grant requires a private server, joins
  the running shared service so the TUI event stream owns the child (§7).
  Orchestrator dispatch uses `--detach`: it returns pid/log/heartbeat/session
  file immediately and the child keeps writing those durable surfaces; the
  completion observer still wakes the parent. The orchestrator runs the
  read-only restart-reconciliation sweep
  (`python3 scripts/reconcile_dispatches.py --delegation-dir
  .scratch/delegation --logs-dir logs`) at session start or on demand before
  a new wave when it may own detached dispatches — see
  `reference/subagent-supervision.md` §8.
- While a delegated run is in flight, supervision follows RM-022
  (`scripts/watch_agent.py`): a stalled or blocking run is flagged within one
  poll. A dispatch wave runs under the session-tree guard
  (`scripts/session_guard.py`, `reference/subagent-supervision.md` §5) —
  mandatory by contract: it observes workers and workers' workers (depth ≤ 2),
  matches the known failure-pattern registry (empty results, permission
  auto-rejects, identical-retry loops, wave-majority failures, budget
  overrun), and holds abort authority — it fails the session fast instead of
  letting a broken wave burn one.

## Question relay

Two resume paths, one per lane; both preserve the worker's context instead of
restarting it:

- **Subagent path**: resume with the V2 `subagent` tool's `agent` + `sessionID`
  fields (no separate task id field). RM-025 applies — the
  resume call MUST carry `description` (a `SchemaError(Missing key
  ["description"])` otherwise). Record the requirement at the call site.
- **Run-vehicle path**: the dispatch prints the session id; resume with
  `opencode run --session <id>` (`scripts/dispatch_agent.py --session <id>`).
  RM-022 supervision applies while it runs.

Never restart a relayed question in a fresh context while the prior session is
resumable — that discards the worker's state.

Delivery is part of the dispatch contract, not an afterthought: a question
surfaces as `needs-input` (toast + synthetic parent milestone), a stall or
thrash as a warning, and the terminal outcome as one terminal milestone plus
the RM-058 wake — all from the event stream
(`reference/subagent-supervision.md` §7).

## Attribution

Every delegated run emits **exactly one** `kind=agent` run-log record with
non-null `agent` and `model` (schema owner:
`skills/observing-runs/scripts/log_run.py`; RM-001):

- **Run-vehicle (mechanical)**: `scripts/dispatch_agent.py` resolves the
  model from the finished **session row** (`session.model`, read-only through
  the watcher's reader), falling back to the declared binding when the DB is
  unavailable (explicit `--model`, else the target's frontmatter). The
  pre-run line labels the declared value `binding=`; completion prints the
  session-resolved `model=`, and the record uses the session-resolved value —
  so a consumer repo's project wrapper is never recorded as the framework's
  free binding. It sums tokens/cost from the event stream and emits the
  record itself.
- **In-session Task (convention)**: the orchestrator emits the record after
  collecting the result — agent = the dispatched subagent type, model = the
  child run's resolved model (the `model` blob on the child session row, or
  the binding shown in the run header), outcome per
  `reference/delegated-result-contract.md`. `python3 scripts/watch_agent.py
  --json` exposes the session `model` so this needs no raw DB reads by hand.

## Integration

- RM-069 — observable delegation: `reference/subagent-supervision.md` §7
  (event-driven status, synthetic milestones, controls, degradation) and
  `plugins/delegation-observer/README.md`.
- RM-022 — supervision: `reference/subagent-supervision.md` (heartbeat,
  bounded calls, watchdog); this document adds the run-vehicle dispatch form
  and the attribution line.
- RM-023 — delegated-result contract: `reference/delegated-result-contract.md`
  (empty or malformed = failed run, never clean).
- RM-024 — retry / vehicle-switch: a failed delegation is retried at most
  twice on the same vehicle, then switched or taken over inline.
- RM-025 — Task resume requires `description`: recorded at the call site in
  §Question relay.
