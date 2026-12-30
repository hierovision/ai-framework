# ADR-0018 — Detached dispatch durability: recovery record + read-only reconciliation sweep

## Status

accepted 2026-12-30

## Context

RM-058/RM-069 made detached run-vehicle dispatches observable while they run
(heartbeat, stream tee, completion observer wake, worktree confinement). The
durability ceiling is after the orchestrator or host restarts: a detached
child can be orphaned, its wake target can disappear, and the files persist
while nothing classifies or re-drives the run. Two earlier observed defects
(RM-044) also weakened the signal: the injected heartbeat guidance did not
pin the watchdog's UTC `YYYY-MM-DDTHH:MM:SSZ` grammar or warn a
permission-restricted child away from an auto-rejected `date` command, and an
empty final result without `--contract` was recorded `success`.

The owner chose a file-based model with no new service, daemon, or external
engine, and split multi-phase checkpoint semantics to RM-064.

## Decision

1. **Durable identity for new detached runs.** `dispatch_agent.py --detach-child`
   writes `<heartbeat>.recovery.json` atomically after preflight/worktree
   resolution and before `opencode` launches, then updates it atomically when
   the `opencode` process and child session become known. Schema v1 carries
   `schema_version`, `run_id`, `created_at`, `agent`, `cwd`, absolute
   `heartbeat`, `prompt_file`, `result`, `logs_dir`, `dispatch_log`,
   `session_file`, nullable `worktree`/`branch`, nullable `wake_to`/
   `wake_agent`, `server_mode` (`standalone` | `shared`), nullable
   `child_session`, and nullable `dispatcher`/`opencode` PID + `/proc` start
   tick pairs. Prompt text is never stored. The same `run_id` is supplied to
   the existing `log_run` record; the run-log schema is unchanged.
2. **Read-only reconciliation sweep.** `scripts/reconcile_dispatches.py`
   scans default-discovery `.progress` files with a detached sibling
   dispatch log or recovery record (plus repeatable `--heartbeat PATH`),
   reuses `observe_completion.current_entries` for current-attempt scope, and
   reports. It never imports `dispatch_agent`, writes the session DB,
   delivers a wake, kills a process, lands a worktree, or resumes a session.
   Every session DB read uses the shared adapter's `file:...?mode=ro` URI.
3. **Legacy corroboration without guessing.** Without a recovery record, the
   child session comes from `<heartbeat>.session` or the dispatch log,
   result/run-log paths from the dispatch log, and detached/wake/worktree
   flags from the gate record when available. A legacy run-log record is
   usable only when exactly one `kind=agent` record matches both the agent
   and the terminal heartbeat's exact UTC second; zero yields `run_log=null`,
   multiple yields `run_log_match=ambiguous` and a `skipped` entry. Nearest-in-
   time matching is forbidden.
4. **Conservative process evidence.** A recorded process is live only when
   its PID exists, is not a zombie, and matches the recorded
   `/proc/<pid>/stat` start tick. Absent PID, zombie, or different start tick
   proves it is gone; an unreadable start tick or unreadable process table is
   unknown. New standalone dispatches are gone only when both recorded
   processes are gone. For `server_mode=shared`, client-PID loss alone never
   proves the server-side child is gone: without a terminal heartbeat the
   read-only session row must carry a terminal `idle_outcome`, otherwise the
   sweep skips the candidate as `liveness-unknown`. Legacy scans match the
   absolute heartbeat path or `--session <child-id>` exactly; observers are
   tracked separately and never prove child liveness.
5. **Claims, races, and classification.** Only the current attempt (latest
   `START` onward) classifies. A current-attempt accepted `WAKE` skips the
   candidate as claimed; an older `WAKE` before the latest `START` does not
   claim. `WAKE_DEFERRED` is unclaimed and retains its reason. With no wake
   line, a live observer (or unknown observer + terminal younger than 330 s)
   skips as `wake-pending`; no wake grace applies when no wake was configured.
   After detached, unclaimed, and confirmed gone: `completed-but-unlanded`
   requires successful terminal evidence (`DONE`, `idle_outcome=succeeded`,
   or the shared terminal-result predicate), a non-empty result file or
   session result text, and no proof of landing (pending result collection or
   unlanded/dirty worktree changes). A clean worktree whose branch tip is
   already an ancestor of `main` is landed; missing worktree/branch evidence
   never proves landing. Any other candidate with a child session id is
   `interrupted` (resume through `--session`); otherwise `dead` (inspect).
   Corrupt, conflicting, or liveness-unknown evidence is `skipped`, never
   `dead`.
6. **Output and startup convention.** Human output ends with
   `RECONCILE findings=N completed-but-unlanded=X interrupted=Y dead=Z skipped=U`;
   `--json` emits schema v1 with `schema_version`, `ts`, `status`,
   `findings`, and `skipped` (findings carry `run_id`, `wake`,
   `process_evidence`, `terminal_evidence`). Exit 0 = report produced; 2 =
   usage error; 4 = no report could be produced. An absent default delegation
   directory is a clean empty scan. The supervisor reference makes running
   the sweep at orchestrator session start or on demand an explicit
   convention; no session-start hook exists.

## Guarantees

- A detached run writes durable identity before launch and records exact
  process start ticks, so recovery does not guess from agent + timestamp.
- The sweep is read-only and stateless: no DB writes, no wake delivery, no
  process kill, no worktree landing, no session resume.
- Classification is deterministic and conservative; ambiguous, conflicting,
  or unknown evidence becomes `skipped`, never a false finding.

## Non-guarantees

- No automatic resume, automatic landing, worktree cleanup, wake redelivery,
  retries, or process interruption; the sweep surfaces evidence and an
  action for the orchestrator.
- No exactly-once side effects, no replay, no multi-phase sequence resume
  (RM-064 scope), and no durability if `.scratch` is lost.
- An unclaimed no-worktree result may be reported again until an existing
  observer delivers an accepted `WAKE`; accepted wake is not proof of landing.
- Shared-service non-terminal orphans remain `skipped/liveness-unknown` unless
  the session store supplies terminal evidence.

## Boundaries retained

The dispatcher timeout contract (opt-in positive `--timeout`, no implicit
wall-clock kill), the RM-054 session-guard watermark/budget/watch-wrap and
kill-authority semantics, the persona permission/model bindings, workflows,
eval definitions, and run-log schema are unchanged. RM-064 owns multi-phase
checkpoints and exactly-once exclusions.

## Related

- RM-044 (heartbeat UTC-Z guidance + permission fallback + empty-result
  classification) — delivered in the same change.
- RM-062 (this decision), RM-064 (excluded multi-phase checkpoints).
- `reference/subagent-supervision.md` §8; ADR-0015 (observable delegation);
  ADR-0008 (plan lifecycle).
