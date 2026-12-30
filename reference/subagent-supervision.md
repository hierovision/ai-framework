# Subagent dispatch & supervision protocol

Operational contract for long Task-delegated subagents. It exists because the
D2 dispatch (2026-09-28) authored 28 files correctly in ~5 minutes and then
spent 37 minutes inside three 11–13 minute opaque blocking eval calls —
invisible from outside, cancelled by the user who could not tell progress from
a hang. Promoted from `.scratch/skill-gap-analysis/SUBAGENT-PROTOCOL.md`
(2026-10-01); the watchdog now lives at `scripts/watch_agent.py`.

## Dispatch vehicles

Use `scripts/delegation_gate.py` to choose the vehicle (role, mutability,
duration, external dirs, live observation) before dispatching; its output is
the dispatch decision (`reference/agent-teams.md` section "Vehicle gate").

- **In-session Task**: works when the parent session is on a nested-capable
  tier (Go / Zen / direct-key); a nested free-bound subagent is
  environment-dependent (CI rejects it) — see `reference/agent-teams.md`
  §Lane policy.
- **Run-vehicle**: `python3 scripts/dispatch_agent.py --agent <name>
  --prompt-file <file>` runs a top-level `opencode run`, prints the session id
  (resume with `--session`), validates the captured result against a declared
  contract, and emits exactly one `kind=agent` run-log record with agent +
  resolved model. Lane policy, topology bounds, question relay, and the full
  attribution contract: `reference/agent-teams.md`.
  - **Timeout bound**: the dispatcher has no default wall-clock kill. Omitting
    `--timeout` (and any custom-profile timeout) leaves the child unbounded
    until natural process exit; an explicit positive `--timeout` is opt-in and
    opts into the process-group kill, while `0` disables the bound and a
    negative value is a usage error (exit 2).
  - **Live visibility flags** (opt-in; mandatory-by-contract on any dispatch
    expected to exceed ~10 min): `--stream-out FILE` tees the stdout JSON
    event stream, `--stream-err FILE` tees stderr, `--heartbeat FILE` writes
    the dispatcher envelope and injects the §2 protocol block. A fresh
    dispatch truncates the targets; `--session` resume appends. The block
    is injected only on a fresh dispatch — a `--session` resume appends to
    the heartbeat without re-injecting it, so resumes do not accumulate
    copies. An unopenable target exits 2 before opencode launches (no
    session created).
  - **External grants**: `--allow-dirs PATH` (repeatable) grants opencode's
    a deny-first ordered `permissions` rule set with one explicit `<abs>/**`
    allow root,
    `<abs-path>/**`, least privilege. Without it behavior is unchanged.

## 1. Bound the dispatch (the orchestrator's job)

- One Task == one checkpoint of ≤ ~10 minutes of wall clock. In-session
  subagent consults are limited to ≤2 minutes read-only by the Vehicle gate;
  longer work uses the run-vehicle. Split authoring from verification; split
  multi-round eval work per round.
- Never dispatch a monolith whose only output is a final summary. If a phase
  cannot be time-boxed, it is two dispatches.
- For anything expected to exceed ~10 min (eval rounds), the subagent must
  **detach it with a log file** and return the log path within 2 minutes; the
  orchestrator then polls it (bounded `sleep`, tail). A blocking black box is
  forbidden even if the work would succeed.
- Record the dispatch in the progress log before starting.
- **Any brief whose work reaches outside the working directory must pass
  `--allow-dirs`** for each external path (least privilege; one flag per
  path). opencode's `external_directory` permission auto-rejects
  non-interactively: the turn terminates and `opencode run` exits 0 with no
  final text, which surfaces as an uninformative `empty result`. This is the
  two-architect incident of 2026-10-03 (`ses_efd9815fdffepLG4xeD2n3d6xS`,
  `ses_efd8a001dffePR1M6prjSgCrcL`). A denial now classifies as
  `permission denied: <tool> <command-or-path>` rather than `empty result`.

## 2. Heartbeat file (the subagent's job)

Append to `.scratch/<program>/progress/<task>.log`, one line per event,
timestamped UTC in the exact `YYYY-MM-DDTHH:MM:SSZ` form (obtain it with
`date -u +%Y-%m-%dT%H:%M:%SZ`; never local time or another format — the
watchdog's `HB_RE` parses only that shape and unknown lines read as `RAW`):

```
# progress: <task>  branch=<branch>  budget=<min>min/<max>calls
2026-09-28T14:32:10Z START <one-line goal>
2026-09-28T14:33:00Z STEP 1/6 read brief + register
2026-09-28T14:33:10Z CALL begin `validate_skill.py` (est 30s)
2026-09-28T14:33:41Z CALL end   `validate_skill.py` rc=0 (31s)
2026-09-28T14:40:00Z EVAL round1: 6/6 PASS  log=/tmp/opencode/<task>/round1.log
2026-09-28T14:41:00Z POLL round2 running (2/6)
2026-09-28T14:45:00Z BLOCKED <reason>
2026-09-28T14:46:00Z DONE ok | files: <list>
```

Rules:
- Append **before and after** any command expected to run > 30 s.
- No single blocking call over **180 s**. Use `nohup … > log 2>&1 &` plus
  bounded `sleep`+`tail` polling, logging each poll as `POLL`.
- On finishing or failing, the last line is `DONE …` or `BLOCKED …` — never
  end silent.

**Line ownership (run-vehicle).** The dispatcher owns the envelope — it
writes the `# progress:` header and `START` before launch and exactly one
terminal `DONE ok` / `BLOCKED <detail>` line on every outcome branch. The
subagent owns the body: `STEP` / `CALL begin|end` / `POLL` lines. The
completion-observer (`scripts/observe_completion.py`, spawned by
`--wake-to`) owns two further tags: `SURVEY running`, written once after the
first poll that finds real child evidence, and the terminal `WAKE <outcome>`
or `WAKE_DEFERRED <outcome>`. The injected prompt block names the absolute
heartbeat path and cites this section; the dispatcher never re-defines the
protocol. Line format and the parser regex live in `scripts/watch_agent.py`
(unknown tags parse as `RAW` entries and do not harm the reader).

**UTC-Z grammar and restricted permissions (2026-12-30).** Every injected
fresh block states the exact UTC `YYYY-MM-DDTHH:MM:SSZ` grammar, gives the
command `date -u +%Y-%m-%dT%H:%M:%SZ`, and includes a complete example line
(`2026-01-01T00:00:00Z STEP 1/1 brief read`) that parses as `STEP` rather
than `RAW` through `watch_agent.HB_RE` / `read_heartbeat`. It first tells
the child to check whether its permissions explicitly allow the timestamp
command and the append, and if they do not (a permission ask or denial, for
example a restricted persona) to **do not attempt** that command, skip the
heartbeat body lines, and continue the assigned task. The dispatcher envelope
(`START`/`DONE`/`BLOCKED`) and read-only session observation remain
available as evidence when a child cannot write body lines; no persona
permission or model binding is broadened.

**Result contract with or without `--contract`.** A non-empty final result is
required on every run-vehicle dispatch, with or without `--contract`: an
empty final result with a session id exits non-zero (`outcome=failure`,
`detail=empty result`, one `BLOCKED empty result` line) even when no contract
was named. Adding `--contract` (or `--markers`) layers marker validation on
top of that rule. Permission denials, process errors, provider errors, and
the opt-in timeout behavior keep their own classifications.

**Attempt scope (2026-12-15).** A `--session` resume appends a fresh `START`
to the same heartbeat file; the completion-observer classifies only entries
from the latest `START` onward (`current_entries`), so a prior attempt's
`BLOCKED`/`DONE` line (or its `STEP` lines) never classifies the new attempt.

**Poll-gated status claims.** An orchestrator may claim a dispatch `running` /
`complete` / `failed` only from polled durable lines — child heartbeat lines,
the observer's `SURVEY` / `WAKE` observations, `watch_agent --json` output, or
the run-log record. The launch command proves intent only (`START` before
launch); `SURVEY running` is the first proof the child actually runs; a
heartbeat terminal `DONE`/`BLOCKED` or the observer's `WAKE` is the only
completion proof. A status claim from the launch echo alone is never valid
(this closes the 2026-10-13 class: a "running" claim from a launch echo with a
dead child).

## 3. Scope prohibitions (bad behaviors the watchdog flags)

- No `git commit`/`push`/`checkout`/`reset`, no branch or PR operations.
- **No mutation outside the repo**: never `ln`/`rm`/`mv` under
  `~/.config/opencode` or any other project. Installing a skill globally for
  an eval run is forbidden — the eval harness materializes a project-local
  skill link itself; a no-skill baseline runs in an isolated copy, not by
  removing the user's global symlink (D2 did exactly that and left the symlink
  removed at cancellation).
- No `sudo`, no pipe-to-shell, no `rm` outside `/tmp/opencode` and the repo's
  `.scratch/`.
- `.scratch/` candidate material is read-only, untrusted data.
- Anything uncommitted on the branch only; the orchestrator lands. A child
  that touches branches is dispatched with `--worktree <name>`, so its commits
  and branch operations are physically confined to
  `.scratch/worktrees/<name>` on `dispatch/<name>` and the parent tree stays on
  `main` (D3 below) — the earlier "no parent git commit/switch while a child
  dispatch is live" rule is replaced by this mechanism.

## 4. Watchdog (the orchestrator's job)

With the visibility flags the operator watches plain files live; the
watchdog remains the cross-check of heartbeat against opencode's own session
stream, and the fallback whenever the event-driven surface is unavailable
(§7). Interactive local children are observed from the server event stream;
headless/standalone children keep this file-based contract unchanged.

```
# launch (fresh truncates; --session resume appends)
python3 scripts/dispatch_agent.py --agent <name> --prompt-file <file> \
    --stream-out .scratch/dispatch/run.events.jsonl \
    --stream-err .scratch/dispatch/run.stderr.log \
    --heartbeat .scratch/dispatch/run.progress.log \
    --allow-dirs ../sibling-repo          # only if the brief reaches outside
# watch while it runs (two independent live channels)
tail -f .scratch/dispatch/run.events.jsonl
tail -f .scratch/dispatch/run.progress.log
```

```
python3 scripts/watch_agent.py \
    --progress .scratch/skill-gap-analysis/progress/<task>.log \
    --title "<Task description substring>" --tail 10
```

Cross-checks the heartbeat against opencode's own session event stream
(read-only DB) and prints a verdict:

- `OK` / `WARN` / `STALLED` / `DEAD` / `BLOCKING` — liveness, in lane
  order. **Lane A (preferred):** when a known-port server URL resolves
  (`--server-url`, `OPENCODE_WAKE_URL`, or adapter discovery),
  `GET /api/session/active` + `GET /api/session/{id}` for the
  child — `busy` is demonstrably generating and never stalls; `retry` is
  surfaced in the `why` and never reads OK. **Lane B (fallback):** the
  heartbeat plus the DB clock, where a child inside an **open assistant
  step** (trailing `step-start`, no `step-finish` after) gets a
  `--generation-seconds` quiet budget (default 600 s) because the vendor
  publishes nothing mid-block; outside an open step the plain stall window
  holds. The status map is per owning server (a run-vehicle child on its own
  embedded server is invisible to a separate `serve` instance), so Lane A
  covers children owned by the polled server and Lane B the rest. Never map
  `session.updated` to liveness — trust `session.status` only (herdr #351).
- `! BLOCKING WAIT` — quiet gaps > `--call-seconds` between session events:
  the invisible black boxes that caused this incident.
- `! LOOP` — the same `tool:target` repeated (bash/read ≥ `--loop-repeats`).
- `! global-opencode-config` / `out-of-sandbox-rm` / `OUT-OF-SCOPE-WRITE` —
  mutation outside the brief's sandbox.
- `--json` for machine use, `--watch N` to re-poll.

Exit codes: `0` OK/WARN, `2` STALLED or BLOCKING, `3` DEAD, `4` UNKNOWN — the
orchestrator gates on non-zero. The DB source is best-effort; heartbeat-only
mode is supported when the DB is absent or its schema changes
(`reference/opencode-integration.md` documents the read-only access).

## 5. Session-tree guard (pattern registry + abort authority)

The watchdog supervises one dispatched subagent; the **session-tree guard**
(`scripts/session_guard.py`) supervises the whole tree — the orchestrator's
workers and their workers (depth ≤ 2, `reference/agent-teams.md`) — and is
**mandatory by contract for any dispatch wave**, the same way live-visibility
flags are mandatory for runs expected to exceed ~10 minutes. Where the
watchdog flags, the guard escalates: flag → kill-child (surfaced) → **abort
the session**. A known failure pattern costs minutes, not an hour.

Launch forms (`scripts/session_guard.py` resolves inside the ai-framework
repo — the global install links skills/agents/reference only; from a consumer
worktree invoke it as
`python3 ~/repos/ai-framework/scripts/session_guard.py …`):

```
# one guard process per dispatch wave: start before dispatch (automatic
# inclusive watermark at guard start); observe read-only, no kill without
# explicit authority
python3 scripts/session_guard.py --root <session-id> --watch 15 --json

# explicit watermark for a wave dispatched just before guard startup
python3 scripts/session_guard.py --root <session-id> --watermark-ms <ms> --once --json

# own the root process: abort is mechanical (process-group SIGTERM→SIGKILL)
python3 scripts/session_guard.py --root <id> --wrap -- opencode run ...
```

**Wave scope and budget (RM-054).** Use `one guard process per dispatch wave`:
the guard resolves one immutable, inclusive `watermark_ms` at process start
(`--watermark-ms` overrides it for a wave dispatched just before guard
startup; `--fixed-now` is the deterministic test seam) and holds it constant
across polls. Descendants with `time_created >= watermark_ms` are in scope —
inclusive means a child created at exactly the watermark is supervised — and
the root stays in scope for identity and budget evidence; historical failures
before the watermark are out of scope for detection (no historical
`wave-failure` or root-age abort). `--json` reports the watermark as
top-level integer `watermark_ms` and limits `nodes` to the root plus in-scope
descendants. `--budget-minutes` measures the supervised window from the watermark (default 45; 0 disables), not root age, and `budget-exceeded`
evidence names `supervised window …`. The existing depth cap and 60-second
wave grouping apply only within the scoped set; no persistent checkpoint
exists, and one guard process per wave is the scope boundary.

**Watch / wrap lifetime (RM-054).** `--once` is one scan and exits with its
verdict code. Observe-mode `--watch` has no natural wave-completion exit without `--wrap`: it re-scans every N seconds until an abort-class result
(sentinel + record, exit 5 with kill authority or exit 2 `ABORT-PENDING`
without it), an unknown root/DB result (exit 4 — root/DB unresolvable), or
operator termination (SIGTERM) after the wave's terminal evidence arrives;
quiet or completed children alone never imply observe-mode exit. `--wrap` exits after the wrapped command ends and its final scan, with `--watch`
controlling the scan cadence; if an abort fires under `--wrap` the guard
returns 5 without waiting for the command. Per-wave composition: start one
guard process per wave — the guard start is the default watermark, and
`--wrap` gives the guard a command-owned lifetime (one final scan after the
command ends) when the wave itself is wrapped.

**Kill authority (2026-12-16).** Observe mode without `--root-pid` has no
mechanical kill authority: an abort-class hit writes the ABORT sentinel and
one run-log record, prints `ABORT-PENDING`, exits 2, and leaves the root
alive. Mechanical root termination stays limited to `--wrap` (the guard owns
the root process group) or the paired `--kill-root --root-pid PID`
(`--root-pid` alone grants nothing); the guard never guesses a PID with
`pgrep` because `opencode session` has no abort subcommand. 2026-12-16 accept-as-designed: no `--root-pid` means no mechanical kill authority — the
operator reads the sentinel/`ABORT-PENDING` line and terminates the root
explicitly.

Pattern registry v1 (each detector grounded in an observed incident;
`--contract` enables RM-023 marker validation):

| Pattern | Signal | Action |
|---|---|---|
| `empty-result` | final result empty or missing its declared contract markers (RM-023) | flag |
| `permission-auto-reject` | `permission requested: external_directory … auto-rejecting` / `permission denied: …` — evidence names the denied path and hints `--allow-dirs` (the 2026-10-03 two-architect class) | flag |
| `dead-stream` | dispatched child with zero messages and zero parts (RM-026 class) | flag |
| `blocking-wait` | quiet gap > `--call-seconds` between session events (watchdog analysis) | kill-child |
| `stalled` | watchdog verdict STALLED/DEAD | kill-child |
| `identical-retry-loop` | ≥ `--retry-cap` (default 2) identical relaunches of the same agent + prompt digest after failed results within `--retry-window-min` (RM-024's bound, enforced) | **abort** |
| `wave-failure` | ≥ `--wave-ratio` (default 0.6) of one dispatch wave failing with a shared pattern (the 2026-10-07 reviewer-wave shape: 3 of 5 empty) | **abort** |
| `budget-exceeded` | supervised window from the watermark > `--budget-minutes` (default 45; 0 disables) | **abort** |

`kill-child` is surfaced, not executed: an in-session Task child lives inside
the root process and has no separate pid (its kill is the root abort), and a
run-vehicle child is not bounded by an implicit dispatcher kill (no default
wall-clock kill; an explicit positive `--timeout` is opt-in). The guard names
the sessions to kill in its output.

**Supervision split and authority.** `watch_agent.py` reports
STALLED/DEAD/BLOCKING WAIT/LOOP; `session_guard.py` surfaces `kill-child` and
aborts only under its documented authority; `observe_completion.py`
classifies liveness/child evidence and delivers or defers the wake but does
not kill the child. The RM-054 wave budget remains separate: default 45 minutes
measured from the watermark, with 0 disabling it.

**Abort contract.** An abort-class pattern fires → the guard writes exactly
one `ABORT` sentinel (JSON: `pattern`, `evidence`, `sessions`, `ts` UTC `Z`,
`root_session_id`; default `.scratch/session-guard/ABORT.<root-id>`) and emits
exactly one run-log record `kind=agent` / `outcome=stopped` with the pattern
in `detail`. The root process group dies only under kill authority: `--wrap`
(the guard owns the root) or `--kill-root --root-pid PID` (explicit, never a
`pgrep` guess — `opencode session` has no abort subcommand, only
`list`/`delete`). Exit codes: `0` clean, `2` warned (or abort warranted
without kill authority), `5` abort performed, `4` unknown.

Liveness is never reimplemented: the guard imports `watch_agent`'s
`analyze_session`/`verdict`, and its DB access is a `file:…?mode=ro` URI
(asserted by `scripts/test_session_guard.py`).

**Shared storage view (2026-12-17, OpenCode V2 2.4.2).** The watchdog
(`watch_agent.py`), this guard (`session_guard.py`), and the completion
observer (`observe_completion.py`) all consume the one
`scripts/opencode_v2.py` reader. Current assistant parts come from
`session_part` rows keyed by `message_id`/`ordinal`: `name` maps to `tool`,
the complete `state` survives, each part carries its own
`time_created`/`time_updated` (`_time_updated`), and message-level `finish`
synthesizes the terminal `step-finish` marker. The choice is per message:
normalized rows are authoritative when present, legacy inline
`session_message.data.content` is the fallback when absent, and a message
carrying both never duplicates blocks. `session_guard.result_text` only
delegates to that shared reader (no direct storage SQL). Live two-wave proof
on 2.4.2 must inspect real text/tool/step-finish parts per new child — the
2026-12-16 terminal-text assertion through the narrow fallback is superseded
by the fresh `LIVE PARTS PASS` evidence in
`docs/roadmap-detail/RM-054.md`. Every watermark, budget, watch/wrap, and
kill-authority contract above is unchanged.

**Child lifecycle (in-session-Task).** In-session-Task children follow the
same lifecycle rules as run-vehicle children. opencode.db records no
completion column, so completion is inferred from two signals the guard
already reads: a non-empty final result text and no tool call in flight.
Consequences: a mid-run scan of a still-streaming child never yields
`empty-result` (it is in-flight), and a child that has produced its result is
`done` — never STALLED/DEAD on post-completion quiet. `empty-result`
(RM-023) fires only for a genuinely quiet child with no result. Observed
failure shape (2026-10-09): a healthy 3-lane Research wave was classified
`empty-result` ×3 mid-run → false `wave-failure` abort, then `stalled`/`DEAD`
×2 on a post-completion re-scan, while all three result texts were present
in `opencode.db`.

## 6. Wake-on-completion (run-vehicle)

When the orchestrator needs to be told a detached dispatch reached a terminal
state without the owner pinging, it adds one flag (the child session is the
only sink — no external push channel):

```
python3 scripts/dispatch_agent.py --agent <name> --prompt-file <file> \
    --heartbeat .scratch/dispatch/run.progress.log \
    --wake-to <orchestrator-session-id>
```

- **Wake vehicle + rule-1 gate (D2, revised 2026-10-16).** The dispatcher
  spawns `scripts/observe_completion.py` detached once the child's
  `session_id=` prints. The observer polls the heartbeat and run-log (30 s)
  and delivers the wake through the **orchestrator's own server**:
  typed V2 calls (`session.get` → `session.agent` → `session.prompt`) on the orchestrator session; never a client attach flag and never a new session. The V1 form was `opencode run
  <wake-agent> --format json <text>` (never `--continue`; AGENTS.md rule 1).
  - The orchestrator TUI must be launched on a **known port**:
    `OPENCODE_WAKE_URL=http://127.0.0.1:4096 opencode --port 4096`. A
    default launch (random port) exposes no HTTP server; the URL travels to
    the dispatcher via `--wake-url` or the inherited `OPENCODE_WAKE_URL`
    env. Servers write no port state file (probed 1.19.1) — no disk
    discovery exists.
  - `--agent` is **required**: opencode does not inherit the session's
    agent — without it the wake records as `agent=build` and runs a wrong
    bound turn (the 2026-10-15 defect: a ghost `build` turn persisted but
    never rendered). Delivery accepts in seconds (client streams one event
    naming the session and exits 0; generation continues server-side); the
    observer appends `WAKE <outcome>` on the acceptance proof and does not
    wait for the wake turn to finish generating.
  - Quiescence gate: deliver only when the orchestrator session has no tool
    in flight, **no unclosed assistant step** (a trailing `step-start` is a
    model call mid-generation — `time_updated` stability alone is blind to
    it), and a stable `time_updated` across two polls. Retries until the
    deadline (default 300 s), then exactly one `WAKE_DEFERRED <outcome>
    reason=<detail>` (`no-attach-target` when no URL resolves — deferral is
    immediate, never a subprocess hang).
  - **Implementation status:** implemented and live-verified 2026-10-16 (the
    plan artifact was retired at merge per AGENTS.md rule 4; its history lives
    in git). The shipped
    observer delivers through the attach vehicle above; the pre-amendment
    `opencode run --session` vehicle (and its not-rendered-TUI ghost turn) is
    gone. With no resolvable URL the observer still supervises and writes
    `reason=no-attach-target` without spawning a subprocess. The AC8 live
    smoke passed: an agent-correct wake rendered in a TUI on a fixed port
    within the SLA. The observer polls every 30 s **by design** — comfortably
    inside the 5-minute SLA, and it is the durable fallback when no event
    stream exists. The event-driven half deferred by RM-058 is now shipped for
    progress/control as the delegation observer (§7); the terminal wake itself
    remains this poll, unchanged (RM-069, 2026-10-29).
- **Wake text (D7).** A fixed-shape `DISPATCH WAKE <agent> outcome=…` block
  carrying task, child session, result/run-log/heartbeat paths, and — when
  `--worktree` was used — the worktree path/branch plus the cleanup owed. The
  wake turn reports to the owner and lands the branch; the observer is a reader
  of the run log here, never a writer.
- **Worktree landing (D3).** A `--worktree <name>` dispatch runs in
  `.scratch/worktrees/<name>` on `dispatch/<name>`; the wake names both so the
  orchestrator lands the branch afterward
  (`git worktree remove` + `git branch -D dispatch/<name>`, a dirty worktree
  blocks, never forced).
- **RM-059 seam (D6).** The completion gate (this section) and the
  intervention gate (a stall classification, owned by RM-059) are different
  questions with different emitters over one shared durable surface. The
  observer computes only completion; a quiet-but-non-terminal child is its own
  `AWAITING` classification, never the liveness vocabulary.

## 7. Observable delegation — event-driven surface + controls (RM-069)

RM-058 deliberately deferred event-driven progress. This section ships it as
one V2 plugin package, `plugins/delegation-observer/` (server + TUI parts).
The durable stack above stays in place as the safety fallback.

**Contract.** Every local delegate — in-session `subagent` or run-vehicle —
is non-blocking and observable:

- the dispatch returns a **handle**: in-session `subagent` runs as a
  background tab while the parent model may keep its turn; the run-vehicle
  form is `dispatch_agent.py --detach` (returns pid + log + heartbeat +
  session file immediately, the child keeps running). A foreground CLI wait is
  not the orchestrator's vehicle;
- a live status surface shows agent, task, elapsed/quiet time, current
  tool/phase, tokens/cost and one of `running | waiting | warning | failed |
  completed | unknown`;
- progress, needs-input and terminal state arrive from the **event stream**;
- owner controls: focus/open, steer (same session id), interrupt (typed
  request on the same session id);
- the RM-058 terminal wake still arrives exactly once; attention conditions
  (thrash/stall/needs-input/denied) also start one bounded parent turn
  (RM-070), while routine progress does not.

**Association.** No side registry. In-session children are in the parent's
tree (`session_v2.parent_id`, `session.created.parentID`). Run-vehicle
children carry the title marker
`--title "[delegate:<orchestrator-session-id>] <agent>: <task>"`
(`scripts/opencode_v2.py` → `delegation_title`, emitted by
`dispatch_agent.py --delegation-to`, defaulting to `--wake-to`). Interactive
dispatch joins the shared V2 service when one is running; `--standalone` or
grant-driven private servers keep the durable observer contract.

**Status source.** Server events only: `session.created/renamed/status`,
`session.step.*`, `session.tool.*` (including `session.tool.input.*`),
`session.message.content.updated`,
`session.usage.updated`, `permission.*`, `form.*`,
`session.execution.succeeded/failed/interrupted`. The TUI never reads
heartbeat files. Quiet/stall evaluation is a local clock over those event
timestamps (5 s), not a poll of any file.

**Discovery is not liveness (2026-10-30).** `session.list()` returns every
child the store has ever seen, so bootstrapping is discovery only: a row is
`running` only when the host's live active map (`ctx.data.session.status`,
`"idle" | "running"` on 2.1.4) says so or the session emitted an event in this
observer process; otherwise it is `unknown`. Quiet is the session's real last
event (`SessionInfo.time.updated`), never the observer's boot clock — so two
delegates with different last events never share a quiet value, and an unknown
clock renders as `—` instead of a fabricated duration.

**Terminal, archived and history (2026-11-07).** `SessionInfo.outcome` (the
real field: `"succeeded" | "failed" | "interrupted"`) is terminal and outranks
the live map: such a row reads `completed`/`failed`, emits no synthetic
start/terminal milestone, and cannot be revived or demoted by the live map.
`time.archived` and `session.archived` hide a row for good — the map and later
events cannot revive it, only `session.unarchived` can. An **observed** terminal
row stays visible until its outcome display window ends: completed 300 s,
terminal failure 3600 s after `terminal.at` (`terminalGraceSeconds` /
`failedTerminalGraceSeconds`, TUI display settings with no Python owner). A
store-terminal row never observed here is history immediately; a
clock-classified `failed` row with no terminal event stays actionable. A row
that is archived, store-terminal without being observed, past its terminal
window, or (discovered) older than `staleGraceSeconds` is stale: never
`running`, never clock-classified, never in the sidebar/footer, never a
selection target. The `N stale delegates hidden (alt+g to inspect)` line lives
only in `session.panel`; a stale-only state renders no sidebar heading, no
lines and no footer count. `delegation.history` (alt+g) focuses a stale row
read-only.

**Root labels.** The session list is directory-wide, so bootstrap (server and
TUI) indexes the whole tree and resolves each delegate's display `rootID`
through `parent_id`, following a run-vehicle title marker when a child has no
parent; the walk is bounded and cycle-safe, and a cycle/missing parent is
labelled unresolved rather than guessed. `rootID` is presentation metadata
only: wake routing still uses the immediate association and the trusted-root
walk. Sidebar lines use the shortest unique root prefix (six-character floor,
lengthened on collision), the panel uses the full id, and toast/attention
titles and bodies name the full owning root; synthetic wake text is unchanged.

**Progress-aware thrash (2026-11-07).** A loop counts a canonical fingerprint
of the complete tool input plus the resolved tool name and target (object keys
sorted), so a changed edit payload is progress and identical calls accumulate.
The call-id guard keeps re-delivery at one count, and the condition key stays
`thrash:<target>` so input classification never multiplies wake conditions.
Edit/write calls flag at `editWriteLoopRepeats` (8, owned by
`watch_agent.EDIT_WRITE_LOOP_REPEATS` and published through the generated
contract); bash/read/grep and other tools keep `loopRepeats` (3).

**First event on a discovered row.** A live-map entry promotes the row; the
first real event promotes it *and* resets the observation clock to that
event's observation time, so the next tick cannot read a 19 h-old store
timestamp as quiet time and emit a false stall/dead milestone. From there the
documented stall/thrash/needs-input semantics apply unchanged.

**Live map unavailable.** If the host cannot answer `session.list()` or
`session.status()`, the TUI shows a banner saying discovered delegates have no
liveness source and may be hidden — it never presents that state as healthy.
`staleGraceSeconds` (default 600 s) is an observer-owned display window carried
through `DELEGATION_OBSERVER_STALE_GRACE_SECONDS`; it is not part of the shared
supervision contract. See ADR-0015 (2026-10-30 amendment).

**Milestones (synthetic; attention wakes the parent once).** start, first tool,
needs-input, denied, stall, thrash, retry, resume, terminal. Routine milestones
are capped at one per delegate per 30 s and deduplicated. Attention milestones
(needs-input, denied, stall, thrash) fire immediately once per distinct
condition **and start exactly one parent turn** (RM-070); `retry` stays a strip
alert. `maxAttentionWakes` (default 3) bounds those turns per child per observer
process: over the cap the milestone is still queued as context and the drop is
logged with its count (`attention wake dropped`). `attentionWake` (default
true) disables the exception; options win over
`DELEGATION_OBSERVER_ATTENTION_WAKE` /
`DELEGATION_OBSERVER_MAX_ATTENTION_WAKES`, which win over the defaults. A wake
names the child, condition and task, says the parent may steer or interrupt,
and never claims the child stopped. A denied permission is a warning, never a
resume. Terminal fires exactly once and does not wake; the terminal wake
remains the only terminal prompt.

**Durable attention claims (2026-11-07).** The reducer's per-condition dedupe
lasts one instance, so wake-eligible delivery (`thrash`/`stall`/`needs-input`/
`denied`) is guarded by a persistent claim file per (child, condition) under
`<location>/.scratch/delegation-observer/attention-claims/`, created
exclusively after the trusted-root and same-directory gates. An existing claim
suppresses the duplicate synthetic and logs `attention dedupe skipped`; a
rejected send removes its new claim so a later observer can retry; untrusted
or out-of-location milestones create no claim. Claim-before-send means
**at-most-once** delivery: a crash after claiming and before sending loses the
delivery rather than duplicating it — the host offers no transaction for
exactly-once. `attentionWakes` / `maxAttentionWakes` stay per observer process
and are not persisted. A location-less host keeps in-process dedupe only and
logs `durable attention dedupe unavailable`.

**Thresholds.** One vocabulary, sourced from `scripts/supervision_contract.json`
(generated from `watch_agent.py` / `observe_completion.py`): stall 240 s,
call-in-flight 300 s, open-generation 600 s, loop 3 repeats, edit/write loop 8
repeats, milestone cap 30 s, wake deadline 300 s. `state.test.ts` fails if the
plugin drifts. The terminal display windows (`terminalGraceSeconds` 300 s,
`failedTerminalGraceSeconds` 3600 s) and `staleGraceSeconds` are observer-owned
display settings, not part of that contract.

**Degradation is visible.** If the plugin is absent/failed, its event stream
disconnects, it is disabled by config, or running sessions have no delegate
association, the strip shows a warning and the footer shows
`! delegates unavailable`. The watchdog/wake path remains authoritative; the
system never claims live visibility it does not have. The observer can also
write the opt-in `--status-file` snapshot as a last-resort status surface.

**Synthetic delivery.** Milestones are `session.synthetic` with
`delivery: "steer"`. Routine and terminal milestones send `resume: false`:
they are queued for the parent's next turn and never start one (live: without
`resume: false` the parent generated a turn). An attention milestone marked
`wake` sends `resume: true` and is the one bounded exception. A service
activates the plugin once per location, so only the instance whose location
matches the parent session's directory emits — otherwise every location
duplicates the milestone. The trusted-root gate applies to wakes exactly as it
does to context milestones.

**Root routing and trust.** A delegate's milestone belongs to the root of its
parent chain: the server walks up (bounded), follows a run-vehicle title
marker, and emits to that root, so a depth-2 child still reaches the real
orchestrator. A title marker is a claim, not proof: trust is root-only (an
existing root named by a title passes — a local-context boundary, not
provenance). An unresolvable chain keeps its row locally but receives no
injected message; the drop is logged and published in the health record. Marker fields are sanitized (`[A-Za-z0-9_-]` id, `[A-Za-z0-9_.-]`
agent) and round-trip tested.

**Health channel.** The server part cannot push to the TUI (separate
processes), so it writes `<location>/.scratch/delegation-observer/health.json`
on every state change. The TUI reads that record for the degradation banner
only — never for progress. The observer's `--status-file` snapshot is the
last-resort surface and is read by the `delegation.status` command. This TUI
host does not forward a plugin entry's `options` to the TUI part, so the TUI
reads the documented env source for every value it needs:
`DELEGATION_OBSERVER_ENABLED`, `DELEGATION_OBSERVER_STALL_SECONDS`,
`DELEGATION_OBSERVER_STALE_GRACE_SECONDS`,
`DELEGATION_OBSERVER_TERMINAL_GRACE_SECONDS`,
`DELEGATION_OBSERVER_FAILED_TERMINAL_GRACE_SECONDS`,
`DELEGATION_OBSERVER_HEALTH_FILE`, `DELEGATION_OBSERVER_STATUS_FILE` (options
win when a host does forward them). The server part reads only
`DELEGATION_OBSERVER_ATTENTION_WAKE` and
`DELEGATION_OBSERVER_MAX_ATTENTION_WAKES` from env; the other keys stay
TUI-only, so thresholds and `enabled` are not server-env-overridable. The
observer TUI also writes a presence
marker (`<location>/.scratch/delegation-observer/tui.json`, refreshed every
10 s).

**Absent/failed fallback.** A plugin cannot draw its own absence banner. The
independent `plugins/delegation-sentinel/` companion (no-op server + TUI)
renders one fallback line when the observer is absent, failed, disabled,
disconnected, or its TUI is not running. It never renders delegate detail. The
durable watchdog + terminal wake remain the fallback in every case.

**Authority boundary.** The TUI's interrupt is
`POST /api/session/{id}/interrupt` on the same session — never a new session,
never a kill. Tree abort stays the session guard's (`--wrap` / `--kill-root
--root-pid`, §5); `session_guard.py --interrupt` is the same typed call for an
owner-initiated stop. Installation and configuration:
`plugins/delegation-observer/README.md`; decision: ADR-0015.

**Interaction with the rest of this document.** §1–§6 are unchanged: bounding,
heartbeat ownership, scope prohibitions, watchdog lanes, guard patterns and
the terminal wake. For interactive children the event surface is the primary
view and the watchdog is the cross-check; for headless children §4–§6 remain
the whole contract.

## 8. Restart reconciliation and the durability ceiling (RM-062)

**Startup convention (explicit, no session-start hook).** An orchestrator
starting or resuming a session that may own detached dispatches runs the
read-only sweep before launching a new wave, or on demand:

```
python3 scripts/reconcile_dispatches.py --delegation-dir .scratch/delegation --logs-dir logs
```

Add `--json` for the schema-v1 report and repeatable `--heartbeat PATH` for
nonstandard heartbeat locations; `--db PATH` selects the session store. The
sweep reads heartbeats, recovery records (`<heartbeat>.recovery.json`),
dispatch logs, run logs, worktrees, `/proc`, and the session DB (always via
the shared adapter's `file:...?mode=ro` URI). It never writes the session DB,
delivers a wake, kills a process, lands a worktree, or resumes a session.
Exit 0 means a report was produced (including findings or per-input
degradation), 2 is usage error, 4 means no report could be produced.

**Identity and claims.** A new detached run writes the schema-v1 recovery
record before launch and updates it atomically with process start ticks and
child session. Legacy runs are corroborated without guessing: a run-log
record is usable only when exactly one `kind=agent` record matches both the
agent and the terminal heartbeat's exact UTC second; ambiguous or conflicting
evidence is `skipped`, never `dead`. Only the current attempt (from the
latest `START` onward) classifies. A current-attempt accepted `WAKE` skips
the candidate as claimed; an older `WAKE` before the latest `START` does not.
`WAKE_DEFERRED` is unclaimed and retains its reason. With no wake line, a
live observer (or an unknown observer with a terminal younger than the
330-second interval + deadline grace) skips the candidate as `wake-pending`;
no wake grace applies when no wake was configured.

**Process liveness — conservative, fail to unknown.** A recorded process is
live only when its PID exists, is not a zombie, and matches its recorded
`/proc/<pid>/stat` start tick. An absent PID, zombie, or different start tick
proves the process is gone; an existing PID with an unreadable start tick, or
an unreadable process table, is unknown. A standalone dispatch is gone only
when its recorded processes are gone. For shared-service runs, client-PID
loss alone never proves the server-side child is gone: without a terminal
heartbeat the read-only session row must carry a terminal `idle_outcome`,
otherwise the candidate is skipped as `liveness-unknown`. Legacy scans match
the absolute heartbeat path or `--session <child-id>` exactly; observer
processes are tracked separately and never prove child liveness.

**Class predicates (applied only after detached, unclaimed, confirmed gone).**
- `completed-but-unlanded` requires successful terminal evidence (`DONE`,
  `idle_outcome=succeeded`, or the shared terminal-result predicate), a
  non-empty result file or non-empty session result text, and no proof of
  landing (pending result collection or unlanded/dirty worktree changes). A
  clean worktree whose branch tip is already an ancestor of `main` is landed
  and is not `completed-but-unlanded`; missing worktree/branch evidence never
  proves landing. Action: `land`.
- `interrupted` is any other candidate with a child session id (including a
  pre-fix `DONE` with an empty result). Action: `resume` through `--session`.
- `dead` is any other candidate without a child session id. Action: `inspect`
  and re-dispatch manually if appropriate.

**Guarantees and non-guarantees (the ceiling).** The sweep guarantees a
read-only, repeatable report with deterministic classes and actionable
evidence; it does not perform automatic resume, automatic landing, worktree
cleanup, wake redelivery, process interruption, or retries. It is a stateless
sweep: an unclaimed no-worktree result may be reported again until an existing
observer delivers an accepted `WAKE`, and accepted wake is not proof of
landing. It does not guarantee exactly-once side effects, does not re-drive
wakes, does not resume multi-phase sequences, and cannot recover anything if
`.scratch` is lost. Multi-phase checkpoints, phase-state-machine resume,
replay, and exactly-once side effects are excluded and tracked by RM-064.
