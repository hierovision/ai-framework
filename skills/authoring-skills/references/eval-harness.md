# Eval harness contract — fixtures, matcher, lanes, quarantine

The contract the fresh-agent eval runner (`scripts/run_behavioral_eval.py`)
enforces on every skill's `evals/evals.json`. Schema and event-stream envelope
live in `references/eval-assertions.md`.

## (a) Fixture materialization & prompts

The runner copies each eval's `files[]` into a fresh temp workdir (the
`beval-*` prefix) at their **source-layout paths** — an
`evals/fixtures/<name>/foo.md` fixture materializes under
`<workdir>/<skill>/evals/fixtures/<name>/foo.md` (workdir root = repo
root). Prompts must name both the workdir root and the materialized skill
location explicitly: the `observing-runs` eval-1 precedent
(`skills/observing-runs/evals/evals.json:8`) reads *"the working dir has
the skill at `skills/observing-runs/`"*. **The artifact destination
belongs to the prompt** (the matcher resolves `expect.artifact[].path`
under the workdir root); treat the fixture tree as INPUT-only. A prompt
naming only `fixtures/lean-roadmap/` costs two local rounds.

## (b) The artifact matcher

`assert_artifact` (`run_behavioral_eval.py:418-483`) has **two surfaces**,
either satisfying one `expect.artifact` entry: (1) the workdir filesystem
via `glob.glob(target, recursive=True)` reading each match and checking
every phrase in `phrases[]` (whitespace-normalized, case-insensitive);
(2) `edit` tool events matched via `fnmatch.fnmatchcase` on the
`filePath` (`**/name` collapses to `*`). Surface 1 is alive on the initial
turn; surface 2 is the live channel after the `finally`-cleanup at line
~742. A miss surfaces as one of two shapes (AC3, D2): when a file matched
the glob but none contained every phrase, the message reports `artifact
phrases missing: [...] (file matched: <path>)` — artifact found, content
missed vocabulary. When no file matched, the legacy lump at
`run_behavioral_eval.py:480-482` keeps `no file matching '<glob>'`.
`expect.artifact[]` count thresholds are **intent only** (no `count`
class — RM-003 pass 5). Per-eval `timeout` (default 240s, env
`BEVAL_TIMEOUT_SECONDS`) is the stall budget; `deferred: true` excludes
from default runs (re-include with `--include-deferred`).

## (c) Lane & tier precedence

Both eval workflows PIN the runner via `--model`:
`.github/workflows/eval-behavioral.yml:163` (scheduled, weekly, sharded)
and `.github/workflows/eval-per-change.yml:283,286` (per-change matrix,
`core` + `default`). Scheduled-CI lane as of 2026-10-09: both pin
`--model opencode-go/deepseek-v4.1-flash` (go-first flat-rate policy);
re-verify against the workflow files when touching this contract.
**Precedence: `--model` WINS over a manifest's `default_model_tier`** —
loader fallback (`run_behavioral_eval.py:99`: `tier =
data.get("default_model_tier", "free")`); resolution at
`:622/:674/:708/:749` (`model or e["model_tier"]`) selects the flag when
present. Under a pinned CI lane the marker is **inert** — it only steers a
manifest-only local invocation.

The **tier-conflict warning** (a declared manifest tier disagreeing with
`--model`) fires only OUTSIDE `--ci` mode (`run_behavioral_eval.py:1266`
returns empty under `ci_mode` or no flag) and only for a tier actually
DECLARED (per-eval or top-level `default_model_tier`; the loader's `"free"`
fallback at `:99` is not a declaration, `:115-116`).

The `--ci` flag (auto-enabled by `CI=true` or `AI_FRAMEWORK_FREE_TIER=1`)
gates `assert_ci_free_model` (`run_behavioral_eval.py:842`), which accepts
three prefixes: `*-free` (the $0 opencode tier), `opencode-go/*` (the Go
flat-rate tier), and `deepseek/*` (the legacy direct-key lane). Zen
pay-as-you-go (`opencode/*`, non-free) is never allowed in CI.

**RM-056 lane fallback (2026-10-12).** The CI lane may switch — for that run
only, never a re-bind — to the `deepseek/deepseek-flash` direct-key lane when
the run's own log proves a MODEL/opencode-service degradation: provider-classed
deaths (the model-resolution class, the dead-session `UnknownError` wrapper, or
— since 2026-11-01 — a zero-event stall that produced a first stdout line,
`stall (first line <N>ms)`; never the external-directory auto-reject class and
never `stall (no first line)`, which is a launch/env failure). The switch is
recorded (`lane-degradation-evidence:` then `lane-switch:` records) and marked
in the eval report (`lane` / `fallback_carried`), so a fallback-carried green
run records it honestly. The `-free`/zen selection semantics and the
`--model`-wins precedence above are unchanged; routing policy stays RM-039 /
ADR-0013's domain. Rehearsal stub modes (no model, no network):
`:FALLBACK-DRILL:` (the model-resolution class), `:STALL-DRILL:` (the
first-line stall class), `:STALL-NOFIRST-DRILL:` (its launch/env negative) and
`:EXTERNAL-REJECT:` (the env class that must never switch).

**Escalation cover counts evals, not strings.** `eval-report.py lane-status`
measures a run's degraded share from the `eval` key of each
`lane-degradation-evidence:` record, so the switch `detail` — capped at 512
chars, where a mass degradation (dozens of long keys) loses keys and its
closing paren — can never shrink or inflate the number. Both sources of a
key are shape-validated against `<skill>#<id>` (non-empty skill, exactly one
`#`, non-empty id, no whitespace): the record `eval` field and the legacy
switch string. A class label or an incomplete token (`s#`, `#2`,
`designing-architecture#`, a key cut at the cap) is therefore not counted in
any path — record field, legacy string, mixed union, lane-row display, or the
`by_eval` grouping — and the lane row shows `null` rather than a malformed
value. Threshold (50% of a run, or two events in 30 days) and
the report's output schema are unchanged.

**Five-sibling manifest audit** (marker = tier-intent tag, not steering;
no manifest edits per plan scope). All five carry `default_model_tier:
"free"` at evals.json line 3: `auditing-supply-chain`, `modeling-threats`,
`handling-security-incidents` are silent on tier intent;
`reviewing-security`'s authoring round ran on the legacy direct-key lane
(marker is advisory, real lane was paid); `sourcing-external-skills` notes
`model-tier variation deferred, harness pins one tier` (marker is a soft
default, harness lanes dominate).

## (d) Quarantine & selection diagnostics

An eval that fails **3 consecutive runs** moves to `status=quarantined` in
`logs/quarantine.json` (RM-003 AC9; `scripts/quarantine.py:42`, threshold =
3). A success resets the counter on a watching entry; a quarantined entry
needs `rehab_runs` (default 3) consecutive passes to rehabilitate. The list
is CI-owned; local Layer-2 advisory runs must pass `--no-quarantine` so
they never write to it. **Mid-iteration hazard**: after three consecutive
failures across rounds, every default eval auto-quarantines and the next
launch is a silent no-op (exit 0, stdout `no evals selected`). The
authoring loop — failures EXPECTED until the body converges — is the one
workflow guaranteed to trip this. Friction-log item-4b (2026-10-09, D8
launch, all four default evals quarantined) is the worked example. Two
honest paths back: **`--include-quarantine`** re-includes deliberately
re-tested evals (`eval_pass` reflects the retry,
not the quarantine state); **per-skill manual reset** removes the skill's
entries from `logs/quarantine.json` (or `python3 scripts/quarantine.py
clear <skill>#<eval_id>`). A `--reset-quarantine` flag is documented as a
path, not implemented. The shipped diagnostics
(`run_behavioral_eval.py:1443-1453`, AC4/D2) print per-skill counts with
the gate that excluded them and the flag that re-includes —
`no evals selected for <skill>: N quarantined (re-include with
--include-quarantine), ...`; the bare message is only the fallback when no
gate accounts for the empty selection (`:1454`).

## (e) Fixture roots, sanitized staging, quota checkpoints (RM-078 / RM-016 / RM-079)

**Fixture root is the parent directory (RM-078).** `augment_prompt` derives
the target repo root from the common path of the materialized fixture
destinations' **parent directories** —
`os.path.commonpath([os.path.dirname(rel) for rel in rels])`. A single-file
fixture (`.../cicd-migrate/AGENTS.md`) therefore names `.../cicd-migrate`;
the old `commonpath(rels)` named the file itself and made agents treat it as
the repo root. Multi-file roots are unchanged (sibling files share the same
parent). 15 single-file evals across 8 skills were fixed; no eval manifest
(`expect`/`expected_behavior`) changed.

**Sanitized per-run config staging (RM-016).** `invoke_opencode` never runs
against the ambient config root. Each invocation stages a per-run
`XDG_CONFIG_HOME` under its `beval-*` workdir
(`<workdir>/.opencode-v2/config`): real (non-symlink) copies of every skill
with `evals/`, `node_modules/`, `__pycache__/` and `.scratch/` excluded, plus
the ambient agents, plugins and `reference/` corpora and the remaining config
keys preserved. `permissions` is rebuilt through the V2 permission helpers
(deny-first `external_directory` with allows only for the run workdir, the
staged config, and the agent/plugin/reference source dirs); the ambient config
root and its `skills/` tree are never allowed, so `evals/evals.json` answer
keys are unreadable. Per-eval fixture materialization (`files[]` → workdir) is
unchanged, including cited files under a source `evals/` directory. An
unreadable/non-object ambient config raises `EvalConfigError` and fails closed
before any opencode spawn. `OPENCODE_CONFIG_CONTENT` / `OPENCODE_CONFIG_DIR`
are stripped from the child env.

**Scope of the staging guarantee (2026-12-14 live check).** Staging removes
the answer key from the installed/sanitized layout — the 2026-09-28 defect —
but it is not an OS sandbox: OpenCode's `external_directory` check for
`shell` is best-effort, and a fresh agent that searches the host filesystem
can find the repo checkout (`sourcing-external-skills#7` did: `sed`/`ls`/
`grep` against `<repo>/skills/sourcing-external-skills/evals/evals.json`).
That host-checkout shell read is a dated residual; OS-level filesystem
isolation is a follow-up.

**OS-level filesystem isolation (2026-12-15, RM-016 follow-up).** `invoke_opencode`
wraps every `opencode run` argv via `sandbox_argv`: `unshare --user
--map-root-user --mount sh -c 'mount --make-rprivate / && mount -t tmpfs
tmpfs <mask> && … && exec "$@"' beval-sandbox <opencode argv…>` — every
checkout path is masked by an empty tmpfs inside the child's mount namespace:
the repo root and every existing `git worktree list` checkout (the first
isolated live check, 2026-12-15, found the answer key in another worktree —
`~/repos/worktrees/ai-framework/opencode-v2/skills/.../evals/evals.json`;
nested masks are dropped as a parent tmpfs already hides them). The workdir
and staged config stay writable. `sandbox_check` runs before the spawn: when
the namespace cannot be created the eval fails closed with `eval isolation
unavailable: …` (an `outcome="error"` record, no opencode session). GitHub
`ubuntu-latest` (24.04) needs the
`sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` step (both
eval workflows carry it).

**Provider quota windows checkpoint — they are not content failures (RM-079).**
`detect_provider_quota` reads only structured evidence: an `error` event's
`error` object (`type="provider.go-limit"` / status 429 / `retryAfterMs`) or
an HTTP 429 line in the server stderr; quoted prose, text events, and tool
output never trigger it. On detection `run_eval` stops before assertions,
retries, continuations, or quarantine: it writes one `kind=eval` record with
`outcome="error"`, `eval_pass=None`, `detail="provider-quota: type=… status=429
retry_after_ms=… reset_at_epoch_ms=… observed_at_epoch_ms=…"`, persists the
turn streams, and returns `passed=None`. The suite prints `INFRA  <key>`,
exits **3** before RM-056 fallback re-attempts, and atomically writes
`<logs-dir>/provider-quota-resume.json` (version-1 schema: `selection` with
eval fingerprints, `pending` keys in original order, `results` with measured
content verdicts only, `quota` metadata).

Resume: `--resume-queue PATH` validates the queue (model, logs-dir, eval
fingerprints — a mismatch exits **2** before any model call). Before the reset
instant it exits **3** without invoking OpenCode; after it, it runs only the
pending cases in fresh isolated sessions and merges pre/post verdicts without
duplicates (one final content verdict per eval key). If the checkpoint has no
reset instant, `--quota-reset-at <RFC3339>` is required — the runner never
guesses or sleeps. A completed queue is idempotent.

**Opt-in all-turn stream persistence.** `BEVAL_PERSIST_ALL_STREAMS=1`
persists every turn's stream for green evals too (default stays
failure-only); used by the RM-016 live independence audit.
