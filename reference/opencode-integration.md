# OpenCode integration facts (V2, dated, volatile)

Single home for the OpenCode V2 facts this library relies on. The vendor API
changes; re-verify against the linked docs before relying on any line.
**Behavioral facts validated 2026-10-26/27 against opencode `2.1.4`; the
`2.4.2` upgrade passed the canary on 2026-11-17** (evidence under
`.scratch/v2-canary-2.4.2/`, read as the legacy fallback and imported into
`$XDG_STATE_HOME/opencode-upgrade/v2-canary-2.2.7/` on the first state write).
Notes that cite `2.1.4` are the original probes;
the canary revalidated version, service, model catalog, stability, config/
plugin load, and migration, not every line.

The supported install uses the default `~/.config/opencode` root. The V1
`opencode-ai` package stays installed but shadowed for the retention window;
the V1 config plus a pre-upgrade DB backup are the full restore.

## Binary, package, version

- Package: `@opencode/cli@2.4.2` (never the legacy V1 package, never `latest`).
- `opencode --version` prints `opencode v2.4.2` (the exact string is
  `opencode v2.2.7`).
- `opencode run` flags: `--agent`, `--model/-m` (`provider/model#variant`),
  `--session/-s`, `--continue/-c`, `--fork`, `--format <default|json>`,
  `--file/-f`, `--title`, `--thinking`, `--auto`, `--standalone`,
  `--server URL`.
- There is **no `--dir`**; the working directory is the child process `cwd`
  (and `PWD`). There is **no `--skill`** flag — resolve the skill from the
  installed layout and run from its directory.
- Log level is `OPENCODE_LOG_LEVEL=ERROR` in the environment. The eval lanes
  do not pass CLI log switches; post-smoke's loader probe is the one exception
  (global `--log-level info --print-logs` to capture the plugin startup line).
- Root `-m` / `--agent` were removed; emit only `run --agent` / `run --model`.

## Install and config root

- Package: `@opencode/cli@2.4.2` (never the legacy V1 package, never `latest`).
- `opencode --version` prints `opencode v2.4.2`.
- Supported upgrade: `opencode upgrade <target> --method
  <curl|npm|pnpm|bun|yarn|vp|brew|winget>`; this machine uses yarn-global.
  For the **same-version** migration use `yarn global add
  @opencode/cli@2.2.7`: `opencode upgrade 2.2.7` reports "already installed"
  and skips, so the official package install is the migration step.
- Config root: `~/.config/opencode` (or `XDG_CONFIG_HOME`). The reviewed
  config is staged by `scripts/stage_opencode_config.py --backup`, which
  backs up the V1 tree and links agents/skills/reference via `install.sh`.
- The legacy V1 `opencode-ai` package (version 1.19.4) is shadowed for the
  retention window; the V1 config plus a pre-upgrade DB backup are the full
  restore.
- The versioned wrapper/cutover is retired (ADR-0017; ADR-0014 is the
  historical one-time cutover record). If yarn refuses the existing custom
  `~/.yarn/bin/opencode` link during the migration, remove that one symlink
  first; `yarn global add @opencode/cli@2.2.7` recreates it.

## Version upgrades (supported)

`opencode upgrade <target> --method yarn` is the live command.
`scripts/opencode_upgrade.py` is the pre-merge helper:

- `status` / `doctor` — command, resolved binary, config root, pinned/live/
  latest, last canary/verify, the next command, and (when present) the
  detached supervisor's phase, pid liveness, log, and exact next action
  (`supervisor.json`). `status`/`doctor` are read-only.
- `check --pins-only` — offline consistency across every active pin seam; CI
  runs it. `check --remote` drives the weekly issue-first drift workflow.
  `check --pr` is a **local/manual** release gate (it requires the ADR
  amendment's canary record); CI runs only `check --pins-only` and the
  hermetic suite.
- `plan --to X` — target plugin/OpenTUI/solid-js matrix and the breaking
  changes between the current and target releases; no writes.
- `canary --to X` — installs into `.scratch/v2-<version>-prefix`, runs C1–C8
  + migration, typechecks/tests the three plugins against the target
  `@opencode/plugin`/OpenTUI, runs a debug-TUI setup smoke, and stops its
  scratch services. Evidence: `$XDG_STATE_HOME/opencode-upgrade/v2-canary-<version>/`
  (legacy `.scratch/v2-canary-<version>/` is read as a fallback). Apply requires
  **fresh hardened** evidence (`zero_migration`, `target_only_ids`, and the
  measured migration verdict); legacy/incomplete evidence is refused with the
  exact `canary --to <pin>` command.
- `prepare --to X` — bumps `VERSION_PIN`, the docs/reference/README and
  plugin peer/README roots, refreshes lockfiles, and appends the dated ADR
  amendment. Lockfiles are generated and validated in a fresh temp copy per
  plugin (`npm install --package-lock-only --include=optional` then
  `npm ci`), never by an incremental `npm install` in the real plugin tree and
  never against an existing `node_modules`; the resulting lockfile is copied
  into the plugin directory. `--dry-run` writes nothing.
  `--open-pr` runs the **local pre-PR gate** first: the four opencode suites
  (`test_opencode_upgrade.py`, `test_opencode_v2_canary.py`,
  `test_opencode_v2_post_smoke.py`, `test_stage_opencode_config.py`) and
  `check --pins-only`, all before `git add`, `git commit`, `git push`, or
  `gh pr create`. A gate or lockfile failure exits nonzero, writes
  `.scratch/opencode-v2/prepare-<pin>-failure.json` naming the failed stage
  (`lockfile:<plugin>`, `suite:<file>`, or `pins-only`), restores every written
  seam/plugin/lockfile/ADR file (a generated lockfile is removed), leaves state
  at its prior stage, and opens no PR.
  `prepare` also writes a deterministic
  `.scratch/opencode-v2/prepare-<pin>-manifest.json` (sorted paths, added/
  removed counts, and the changed `VERSION_PIN` lines; no timestamps). At
  `--open-pr` the manifest is reconciled with the **actual PR change set**
  (`git diff --name-only $(git merge-base main HEAD)...HEAD` plus the index),
  so any pre-existing branch commit or stray staged path becomes a manifest
  row and makes the classifier non-machine; a missing merge-base is a named
  refusal before commit/push/PR. The commit is path-scoped to the generated
  files (`git commit -- <paths>`), so a pre-staged unrelated file cannot ride
  the PR. The machine-only classifier is exposed now for the Phase 2
  `--auto-merge` lane: only the pin seams,
  plugin manifests/lockfiles/READMEs, `README.md`,
  `reference/opencode-integration.md`, and the ADR-0014 amendment may change;
  `scripts/opencode_v2.py` is allowed **only** for its `VERSION_PIN` line; any
  test, canary, post-smoke, orchestrator, or other path makes the diff
  non-machine, and a missing/empty manifest fails closed.
- `prune --keep N` — remove old scratch prefixes/compat dirs and the state-dir
  `v2-canary-*` evidence beyond `--keep` (the current pin is always kept).
- `verify --to <pin>` — the narrow recovery for a **smoke-only** failed apply.
  It runs the full post-smoke against the explicit repaired default
  (`--default-bin` / `--link` / `~/.yarn/bin/opencode`), archives the prior
  artifact under the existing `.failed-<stamp>` / `.previous-<stamp>`
  convention, writes `verified: true`, and advances state to `applied`. It
  never backs up, installs, or migrates. Before the smoke it reads
  `service status`: when stopped it starts the service and stops **only the
  service it started**; when already running it leaves it running. An
  unreadable status is a refusal — verify never relies on the CLI's implicit
  service auto-start. It is eligible only for a completed smoke (non-empty
  `checks`) whose failed stage is one of `binary`, `config-root`, `api`,
  `agents`, `plugin`, `observer`; install, shadow (`config-root` with no
  checks), migration, and `exception:smoke` failures are refused with the full
  apply command.
- `upgrade --to X [--apply] [--resume]` — `check → plan → canary →
  prepare`; with `--apply --drain-acknowledged` it backs up the DB/config,
  runs the official `opencode upgrade`, and post-smokes (`--version`,
  `/api/info`, agents, plugin loader, observer API). It refuses the retired
  versioned layout and prints the migration commands instead.
- `upgrade --channel patch` — resolve the newest `X.Y.Z` inside the pinned
  `X.Y` (never a minor/major; explicit `--to` wins). No newer patch exits 0
  with `already current` / `no newer patch` and runs no plan or canary.
- `upgrade --to <patch> --auto` — one-command pre-merge: plan → canary →
  prepare (clean lockfiles, local suites + pins) → `check --pr` → PR. On a
  clean tracked tree, `main` is switched to `chore/opencode-<target>` (created
  when absent) before the plan; an unrelated branch or dirty tree is refused
  before any plan/commit/push, and `--dry-run` never switches. `--auto
  --resume` on `main` requires recorded state for the target. The Phase 1
  gate runs **inside `prepare` in this lane** and, on a resumed or direct
  call, `auto_pre_merge` runs it before the PR if no gate evidence exists; no
  gate is skipped. Without `--auto-merge` it exits 0 at the PR URL
  with the canary/CI summary.
  `--auto-merge` is opt-in and additionally enables
  `gh pr merge --auto --squash`, but only when the target is a patch in the
  pinned `X.Y`, the Phase 1 manifest is present and `machine_diff` is true for
  the **full PR diff**, the canary passes, the tracked tree is clean, and the
  PR base is `main` with main ancestry (the checkout may be the upgrade
  branch). A refusal leaves the PR open, prints the reason, and records it in
  `.scratch/opencode-v2/auto-merge-<pin>.json`; minor/major and non-machine
  diffs always stop at PR ready. Merge is user-initiated by default.
- **Live plugin corpus refresh.** After shadow repair and before migration,
  the apply replaces the three reviewed plugins in
  `~/.config/opencode/plugins/` with the repo corpus; operator-added plugin
  entries are preserved, and `plugins.v1-backup-<stamp>` holds the old tree.
  A failed copy or version check records `failure_stage: plugin-refresh` and
  leaves the target installed with manual rollback guidance. The post-smoke
  adds `plugin-versions`: every reviewed corpus plugin
  (`auto-compact-at-threshold`, `delegation-observer`,
  `delegation-sentinel`) `package.json` version and non-null
  `@opencode/plugin` peer must equal the target. The 2.2.7 host
  exposed the gap: the repo plugins were 2.2.7 but the live config still had
  2.2.5, so the observer TUI never registered and the panel showed the
  sentinel fallback. Manual repair: `python3 scripts/stage_opencode_config.py
  --plugins-only` with the TUI closed and service stopped.
- `upgrade --to <pin> --apply --detach --drain-acknowledged` — spawn a
  detached supervisor (`start_new_session`, stdio to
  `supervisor-<pin>.log`) and return immediately with the log/status path.
  `supervisor.json` (XDG state dir) records pid/target/phase/log/started/
  updated. The child waits up to 600 s for the OpenCode **TUI** to exit
  (`tui_processes()` excludes `serve`/`--service`), writes phase `timeout`
  and mutates nothing on expiry, then confirms the merged `main` `VERSION_PIN`
  equals the target (phase `pin-check` on mismatch) and that the local
  `scripts/` + `agents/` trees match `origin/main` with no uncommitted changes
  there (phase `tree-check` on divergence; unresolvable `origin/main` fails
  closed). Only then does it stop the service and run the existing apply
  (phases `waiting-tui`, `tree-check`, `stopping-service`, `applying`,
  `done`/`failed`). It never passes `--force`. After a successful
  auto-merge with `--drain-acknowledged`, the auto lane spawns the same
  supervisor; without a drain acknowledgment it stops at merged and prints the
  apply command.
- `upgrade --to <pin> --apply --resume --drain-acknowledged` — resume an
  interrupted apply from the prior artifact: reuse its backup/DB snapshot,
  never create a new backup or reinstall an already-installed target, and
  re-run shadow/migration/smoke. A smoke-only failure delegates to `verify`
  (no backup/install/migration); no prior artifact/backup falls back to the
  full apply. `last-run.md` (XDG state dir) records target, source/target
  versions, result, checks, artifact, backup, merge commit, and next step
  after apply/verify/auto completion. Rollback remains manual; Phase 3 adds
  no automatic rollback.

**State and evidence (2026-11-20).** Upgrade state and evidence live under
`$XDG_STATE_HOME/opencode-upgrade` (default
`~/.local/state/opencode-upgrade`; `OPENCODE_UPGRADE_STATE_HOME` overrides it
for tests): `upgrade-state.json`, `upgrade-<pin>-verify.json`, and
`v2-canary-<pin>/`. `status`, `check --pr`, and `verify` read the existing
repo `.scratch` state/canary/verify artifacts as a fallback and import them on
the first write, so they still work on the 2.2.7 host and from a fresh
worktree after `rm -rf .scratch`. Pre-upgrade DB/config/package snapshots stay
under `.scratch/opencode-v2/pre-upgrade-*` (cited by absolute path in the
artifact). `status` never reports `up to date` while the pinned artifact is
`verified:false` or state is `prepared`; `up to date` requires the pinned
artifact to be `verified:true` regardless of the state file. A post-smoke
failure names `verify --to <pin>`, any other failure names the full
`upgrade --to <pin> --apply --drain-acknowledged` command.

`VERSION_PIN` in `scripts/opencode_v2.py` is the single source: CI exports
`OPENCODE_VERSION` from it, and `check --pins-only` enforces the remaining
seams. Never hand-edit one seam.

Rollback: for a V2 previous default, `opencode upgrade <previous> --method
yarn` plus the pre-upgrade V2-era DB/config snapshot. For a V1 previous default,
restore the original link and the actual `~/.config/opencode.v1-backup-*` tree
(its `opencode.db` when present); the pre-apply snapshot is not a V1 backup.
SQLite backups are mode 0600.

The yarn-global topology installs two packages that each publish an `opencode`
bin: the retained V1 `opencode-ai` package (1.19.4) and the V2
`@opencode/cli@2.2.7`. Yarn links the V2 package as `opencode2` and may leave
the default `opencode` on V1 — the dual-bin collision observed on 2026-11-09.
`scripts/opencode_upgrade.py upgrade --to <pin> --apply --drain-acknowledged`
resolves the installed V2 target (`~/.yarn/bin/opencode2` first, then
`~/.config/yarn/global/node_modules/@opencode/cli/bin/opencode.exe`),
atomically repairs `~/.yarn/bin/opencode` to that package binary (preferring a
relative `opencode2` target), and verifies both `opencode --version` and
`opencode debug paths config` before the post-upgrade smoke. When the target
package is already installed and only the default link is wrong, the apply
skips the official install and repairs/verifies without a Yarn reinstall. A
failed verification leaves the target package and repaired default in place,
records `verified: false` / `rolled_back: false` with the failing stage,
link/package evidence, and the manual rollback guidance; ADR-0017 has no
automatic link/DB rollback. Every apply failure (including a command timeout or
spawn error) writes that named artifact and leaves state `prepared`. A prior
artifact is archived before overwrite: `.failed-<stamp>` for an unverified
predecessor, `.previous-<stamp>` for a verified one. Rollback points at the
actual `~/.config/opencode.v1-backup-*` tree for a V1 previous default (the
pre-apply snapshot is V2-era); SQLite backups are written mode 0600.
`status`/`doctor` report the target package, the default version, `shadow_ok`,
and the exact repair command, and are read-only (no state writes).

## Service and typed API

- `opencode service status` prints the service URL (JSON when running,
  `stopped` when not); `opencode service start|stop|restart` manage it.
- The service requires the `service.json` password; **use `opencode api`**
  (it authenticates) rather than raw HTTP unless a caller supplies an
  authenticated URL.
- Typed endpoints (validated 2026-10-27):
  - `GET /api/session/active` → `{"data": {<sid>: {"type": "busy"|"retry"}}}`
  - `GET /api/session/{id}` → `{"data": {id, model, cost, tokens, outcome,
    time{created,updated,idle}, title, location{directory}}}`
  - `POST /api/session/{id}/agent` body `{"agent": "<name>"}`
  - `POST /api/session/{id}/prompt` body `{"text": "<text>"}`
  - `POST /api/session/{id}/interrupt` → `{"interrupted": bool}`
  - `GET /api/session/{id}/log`
  - `GET /api/agent?directory=<dir>` → `{"data": [agent…]}`
  - `GET /api/info` → `{version, pid, urls, paths, capabilities}`
- The V1 status endpoint and the V1 client attach wake vehicle are gone. Wake uses
  the typed calls above; a 404 preflight defers with `unknown-session` instead
  of creating a ghost session.

## Session store (read-only)

- Path resolution: `OPENCODE_DB_PATH` (test override) > `OPENCODE_DB` >
  `opencode debug paths db` / the vendor location
  (`~/.local/share/opencode/opencode.db`).
- V2 reads/writes `session_v2`, `session_message`, `session_part`,
  `session_inbox`, `event`; V1 `session`/`message`/`part` are migration
  sources only.
- `session_v2` columns used here: `id`, `project_id`, `parent_id`, `title`,
  `directory`, `agent`, `model` (JSON `{providerID,id,variant}`), `cost`,
  `tokens_input`, `tokens_output`, `time_created`, `time_updated`,
  `time_idle`, `idle_outcome`.
- `session_message` columns: `id`, `session_id`, `type`
  (`user|assistant|system|synthetic|idle|compaction`), `seq`, `time_created`,
  `time_updated`, `data` (legacy assistant `content` blocks — `reasoning`,
  `text`, `tool` with `name`/`state` — plus message-level `finish`). On
  current 2.4.2 rows assistant `content` is `[]` and the blocks live in
  `session_part`.
- **Normalized assistant parts (read-only probe 2026-12-17, opencode
  2.4.2).** `session_part` columns: `message_id`, `session_id`, `ordinal`,
  `type`, `call_id`, `time_created`, `time_updated`, `data` (observed row
  types: `reasoning`, `text`, `tool`). `scripts/opencode_v2.py`
  treats normalized rows as authoritative per message: a message with
  `session_part` rows uses those ordered by `ordinal` and ignores its inline
  `content` (so a hybrid message never duplicates blocks); a message without
  them falls back to legacy inline `content`. Normalized tool `data.name`
  becomes the flat `tool` field and the complete `state` survives; each part
  uses its own `time_created` and carries its own `time_updated` as
  `_time_updated`; message-level `finish` still supplies the terminal
  `step-finish` marker. Legacy DBs without `session_part` or without a
  `time_updated` column degrade to inline content and creation-time ages.
  All DB access stays `file:…?mode=ro`; no live storage write occurred.
- Completion/idleness: `session_v2.time_idle` + `idle_outcome` when present
  (migrated rows may carry NULL — degrade to the assistant-message terminal
  marker). `time_idle` is the idle clock, not a per-token clock.
- First V2 boot auto-migrates V1 sessions **one-way**. Migration is batched
  and resumable (`kv.migration.v1-v2` cursor); a truncated run leaves a
  lower-id tail unmigrated, which a later boot resumes. A **completed**
  cursor (`{"phase":"completed"}`) is final only for sessions that existed
  when it completed: V1 sessions created afterwards (for example subagent
  sessions) are never imported by a later boot. The canary and the explicit
  owner-run apply therefore re-arm `{"phase":"sessions"}` with **no cursor**
  before starting V2, wait until the vendor writes `{"phase":"completed"}`,
  and then verify membership. Pre-existing source `session_v2` rows are the
  V2 baseline, not migration phantoms. The apply stops a service it started
  if the post-smoke fails or throws; it leaves that service running only when
  the post-smoke succeeds. Never claim lossless migration without checking
  source-ID membership.
- DB reads use `file:…?mode=ro`. The only mutating API calls are
  `session.interrupt`, `session.agent`, and `session.prompt`. The explicit
  owner-run apply's `arm_migration_phase()` is the sole direct DB write
  (re-arming the vendor migration row); the canary performs that write only on
  its scratch copy.

## JSON event stream

`opencode run --format json` emits newline-delimited JSON with top-level
`type` in `step_start`, `text`, `tool_use`, `step_finish`, `error`, and
`sessionID`; the `part` carries:

| part.type | fields |
|---|---|
| `step-start` | `snapshot` |
| `text` | `text`, `time{start,end}` |
| `tool` | `tool`, `id`, `state{status,input,output,error,metadata,time}` |
| `step-finish` | `reason`, `cost`, `tokens{input,output,reasoning,cache{read,write}}` |
| `reasoning` | `text` |

Tool vocabulary: `shell`, `read`, `edit`, `glob`, `grep`, `subagent`, `skill`.
V1 names (`bash`, `write`, `patch`, `task`) are aliases the eval harness
accepts for consumer manifests and logs. `filePath` is now `path`; the
`subagent` tool carries `agent` and `sessionID`.

## Permissions

- Config uses ordered `permissions` arrays of
  `{action, resource, effect}` (`effect` = `allow|deny|ask`). The **last
  matching rule wins** (proved live 2026-10-27: deny `*` then allow
  `<abs>/**` permits the read).
- Actions: `shell`, `edit`, `subagent`, `external_directory`, `skill`,
  `execute`, `read`, `question`.
- `external_directory` defaults to **allow**; the dispatcher emits a
  catch-all `deny` first and explicit `<abs-path>/**` `allow` rules after it.
  Per-agent `external_directory` is forbidden (the dispatcher owns grants).
- Non-interactive runs auto-reject an `ask`: the tool part is
  `state.status=error` with `state.error` containing "cannot ask the user for
  permission", and stderr carries
  `permission requested: <action> (<target>); auto-rejecting`. Classify it as
  `permission denied: <tool> <target>`, never `empty result`.
- Migration completeness: cutover/apply preflight fails closed unless every
  source V1 ID is present after `phase=completed`. A non-zero residual is a
  hard failure, never an owner acceptance; source `session_v2` baseline rows
  are excluded from target-only accounting. The historical 2026-10-29
  classification (`docs/opencode-v2-migration-classification.json`) records a
  truncated pre-fix rehearsal and is not an acceptance path for new gaps.
- There is no `OPENCODE_PERMISSION` env var. `OPENCODE_CONFIG_CONTENT` /
  `OPENCODE_CONFIG` are recorded as config sources but do **not** activate an
  injected agent/grant under V2 2.1.4; the dispatcher writes a generated
  `opencode.jsonc` under a temporary `XDG_CONFIG_HOME` and links the agent
  corpus. Stop a stale service before changing the config root.
- `execute: deny` on every persona (Code Mode is not needed; it closes the
  policy-bypass class). Re-open only with a named task and a dated record.

## Agents

- Agent definitions live as markdown in the agent directory (`agents/*.md` in
  the repo/global layout, `.opencode/agents/*.md` for a project). The agent
  **ID is path-derived**; `name:` is ignored and must be absent.
- Frontmatter: `description`, `model`, `mode`, `hidden`, ordered
  `permissions`; `temperature` is tolerated by 2.1.4 (probe 2026-10-27) and is
  retained for the council lenses.
- Config-level agents use the top-level `agents` object; the title model is
  `agents.title.model = {providerID, model}`. `small_model` is a deprecated
  compatibility input that normalizes to it.
- `mode`: `primary` / `subagent` / `all` (default `all`). Nested subagents
  (the free tier is environment-dependent) use this `subagent` mode and the
  `subagent` tool.
- `opencode debug agents` returns an empty list in 2.1.4 for config-defined
  agents; the equivalent listing is `opencode api GET /api/agent` (service
  mode), and a live `run --agent <id>` is the existence proof.

## Plugins

- `@opencode/plugin@2.4.2` is the matching runtime package (the legacy V1
  plugin package is not a V2 contract). 2.2.x requires OpenTUI 0.7 (2.2.0) and
  0.8 (2.2.3+); the 2.2.7 plugin peer accepts `>=0.8.1`, and this library pins
  the canary-tested `@opentui/core`/`solid` 0.9.2.
- Shape: `Plugin.define({ id, async setup(ctx) { … return cleanup } })`;
  domain methods (`ctx.model.list()`, `ctx.session.compact({sessionID})`);
  an aborted `ctx.event.subscribe()` loop; cleanup returned from `setup`.
- A V1 default-function export is rejected ("must export a default definition
  with an id and an effect or setup function"); a
  `{id, setup: v1Function}` wrapper loads but is **not** functional (the V1
  event-hook return contract is not executed).
- `plugins/auto-compact-at-threshold/` is the canonical port: startup marker,
  threshold re-arm, compaction call, abort cleanup. The versioned config wires
  it as a **relative local path**: `plugins: ["./plugins/auto-compact-at-threshold"]`.
  A bare `"plugins/auto-compact-at-threshold"` is parsed as an npm package
  spec and fails with `NpmInstallFailedError`; a file path is rejected with
  "configured plugin path must be a directory" (measured 2026-10-29).
- **Options shape (probed 2026-10-29):** a string entry carries no options; an
  object entry `{ "package": "./plugins/<dir>", "options": { … } }` is
  accepted, and the loader forwards `options` to `setup(ctx)` as
  `ctx.options` **for the server part only** — the TUI part receives `{}` on
  2.1.4. A TUI value that must match the server needs an env/file source.
- **Plugin discovery (probed 2026-10-29):** the loader also scans the config
  root's `plugins/*` directories and loads a directory even when it is not
  listed in the `plugins` array. To make a plugin genuinely absent, remove its
  directory. A directory needs a resolvable `server` entrypoint even for a
  TUI-only companion (`{server: undefined}` is skipped); `tui` alone is not a
  loadable plugin. `features.tui` is set from the `<dir>/tui` entrypoint.
- 2.1.4's plugin context has **no log domain** (`ctx` carries
  `app/location/options/agent/.../session/shell`, no `log`/`logger`). The
  plugin writes its structured startup marker to `process.stderr`; run
  `opencode run --standalone --print-logs --log-level info` to capture the
  loader and marker on stderr. (`--print-logs`/`--log-level` exist as global
  flags; evals still use `OPENCODE_LOG_LEVEL=ERROR` and do not emit them.)
- **Plugin entrypoints (probed 2026-10-29, binary `Zg`).** A plugin directory
  resolves its parts as `<dir>/server` and `<dir>/tui` (and `<dir>/rpc`) via
  module resolution — no package `exports` map is consulted. A `tui` entry
  sets `features.tui: true` on the plugin record; the TUI host imports it.
  `GET /api/plugin` (`opencode api GET /api/plugin`) returns
  `{id, source, features, state}` with `state.status` `active` or `failed`
  (with `error`) — the honest source for a degradation banner.
- **TUI plugin context (same probe).** `@opencode/plugin@2.1.4`'s `./tui`
  export defines `Plugin.define({id, setup})` with `ctx.data.listen/on`,
  `ctx.data.session.{list,status,permission,form}`, `ctx.ui.slot`
  (`sidebar.content`, `home.footer.status`, `session.panel`, …),
  `ctx.ui.toast/attention/keymap/dialog/tabs/panel/router`,
  `ctx.client` (typed `session.prompt/interrupt`, `plugin.list`) and
  `ctx.storage`. JSX intrinsics are `box`/`text`/`span`/… from
  `@opentui/solid` (peer; `jsxImportSource` in the plugin `tsconfig.json`).
- **Server event stream + synthetic messages.** `ctx.event.subscribe()`
  yields `OpenCodeEvent` (`{id, created, type, data}`); the vocabulary used by
  the delegation observer is `session.created/renamed/status/step.*/tool.*/
  message.content.updated/usage.updated/execution.*`, `permission.asked/
  replied`, `form.created/replied/cancelled`. `ctx.session.synthetic({sessionID,
  text, description, metadata})` appends a synthetic message **without a model
  turn** (client counterpart: `POST /api/session/{id}/synthetic`).
- `runtime-probe.mjs` proves the module's `setup`/cleanup behavior, but it is
  not loader proof. `plugin list` does not enumerate local directories, so
  post-smoke also runs the real CLI with the versioned config and requires
  both the loader's `loading plugin` line for this directory and the
  `auto-compact-at-threshold initialized` marker. The marker must also carry
  the per-run token the probe passes as `OPENCODE_LOADER_PROBE_TOKEN` (the
  plugin echoes it as `extra.probe`), so a different plugin copy emitting the
  same static text cannot satisfy the check. Three pieces of evidence are
  required: config wiring, runtime probe, and loader log. Canary C7 uses the
  same loader proof for `plugins/canary-plugin`: it wires the directory as
  `plugins: ["./plugins/canary-plugin"]`, requires a `loading plugin` line
  resolving to that directory plus the per-run `canary-plugin initialized`
  marker, and keeps `plugin list` as diagnostic text only (its empty result is
  not a failure).
- **TUI context correction (probed 2026-10-29, live TUI).** The keymap is
  `ctx.keymap`, not `ctx.ui.keymap` (the latter is undefined and fails the TUI
  part at setup). A plugin command registered with `palette: true` / `slash`
  still does **not** appear in this build's ctrl+p palette or slash completion
  (both returned "No matching commands"), while `keymap.shortcuts(id)` resolves
  a declared `bind` — so bindings are the working control surface in 2.1.4.
  There is **no `--port` flag** on the TUI (`Unrecognized flag: --port`), so a
  standalone TUI exposes no server URL.
- **Event shapes that matter (generated 2.1.4 types).**
  `form.created.data = {form: FormInfo1}` (session id nested at
  `data.form.sessionID`); `permission.replied.data.reply` is
  `once|always|reject` (a rejection is a denial, not a resume);
  `session.step.ended.data` carries `finish`, `cost`, `tokens`;
  `session.tool.called.data` has **no tool name** in the TUI-attached stream
  (name/target come from `session.message.content.updated`); the headless
  stream uses the `session.tool.input.*` pair below instead.
- **Headless tool events (probed 2026-10-31, RM-070 drill).** On a raw
  `opencode serve` with no TUI attached, the server emitted
  `session.tool.input.started` (`{sessionID, assistantMessageID, id, name}`),
  `session.tool.input.ended` (`{..., text: "<input JSON>"}`), then
  `session.tool.called` (`{input}` with no `name`) and `session.tool.success`;
  it did **not** emit `session.message.content.updated`. The observer consumes
  the input pair, so tool labelling and thrash detection do not depend on a
  TUI client. This is the host path the live drill exercised.
- **Managed service probe (2026-10-29, extended).** `opencode service set port
  <n>` + `service start` works under an isolated `XDG_CONFIG_HOME` (writes
  `service.json` there; `OPENCODE_PASSWORD` is required by clients). A plugin
  wired in that config root loads in the service: `GET /api/plugin?directory=
  <work>` returns it with `features: {server: true, tui: true}` and
  `state: active`. The list is **location-scoped**: without the directory the
  same call returns `{"data": []}` for the service's own location, so a TUI
  must pass its location (`client.plugin.list({location:{directory}})`) or it
  falsely reads "not loaded". The service also activates a plugin **once per
  location** (work, home, repo), so a per-location side effect (a synthetic
  milestone) must be guarded by the instance's own location.
- **Synthetic messages (2026-10-29).** `session.synthetic` accepts
  `delivery: "steer"|"queue"` and `resume?: boolean`. With default
  `resume` a synthetic started a model turn; `{delivery:"steer",
  resume:false}` queues it for the next turn without generating. TUI plugin
  `options` are not forwarded to the TUI part by the 2.1.4 host (the server
  part receives them); use an explicit env seam if both parts need a value.
- **Delegation association marker (RM-069, 2026-10-29).** A run-vehicle child
  is identified by its session **title**
  `[delegate:<orchestrator-session-id>] <agent>: <task>`, set with `run
  --title` and read from `session.created.title` / `session.renamed.title` /
  `SessionInfo.title`. In-session Task children need no marker (`parentID`).
  This avoids a second registry and any write to the session store.

## Model reasoning control (Go)

- `reasoning_effort` is an OpenAI-style parameter; Z.AI accepts `low`/`high`/
  `max` with thinking enabled. opencode sets it per model
  (`provider.opencode-go.models.<id>.options.reasoningEffort`) or via a
  variant (`--model provider/model#variant`).
- The Go gateway has rejected/mangled it for some IDs (upstream #49551,
  #50818, dated 2026-10-01). Bind an allowed effort or run as-is; re-verify on
  touch.

## Pointers

- `scripts/opencode_v2.py` — the shared adapter (all facts above live there).
- `scripts/opencode_v2_canary.py` / `_consumer.py` / `_cutover.py` /
  `_post_smoke.py` — the operational gates.
- `skills/observing-runs/SKILL.md`, `references/schema.md` — run logging.
- `skills/implementing-features/references/stacks/skills-library.md` — the
  implementation-time rule (never invent a flag/key; cite this file).
- `skills/authoring-skills/scripts/run_behavioral_eval.py` — consumes `cwd`/
  `PWD`, `--standalone`, and per-run `OPENCODE_DB`/XDG isolation.

## Eval startup latency (2026-10-28, extended 2026-10-29 and 2026-10-31)

CI run 40709127604's `validating-ui#1` job killed three attempts at 240 s with
zero JSON events and empty stderr. The same model/auth/runner produced the full
stream for `designing-architecture#1` (206 s) in the same run. A bounded
600 s isolated probe of `validating-ui#1` emitted a complete event stream and
passed in 53–406 s across two isolated probes (406 s inside the 240–600 s band); 60 s-bounded repetitions stalled, so the tail is startup/
provider latency, not an assertion or config defect. The eval now carries
`timeout: 600` (the existing per-eval manifest policy); assertions are
unchanged. `BEVAL_STARTUP_LOG=1` records the spawn command, per-run DB, log
level, and timeout in the CI job log for the next zero-event occurrence.

**2026-10-29 — measured residual, no timeout change.** The isolated
`ci-132` evidence (`.scratch/ci-132/*/run-2026-10-28.jsonl`) records the
same spread: `validating-ui#1` completed in 23.5 s and 57.9 s (assertion
misses), 53.2 s (pass), and 406.7 s (pass); `designing-architecture#1`
passed in 166.3 s; three 60 s-bounded repetitions recorded zero events
(`stability-1/2/3`). The per-change job ceiling is **20 minutes
(1200 s)** and the per-eval stall ceiling is 600 s; the 406.7 s tail sits
inside both. The variability is startup/provider-side (zero-event stalls
versus the same model/auth streaming normally), not an assertion or config
defect. No timeout was raised and no retry-until-green was added.

The runner now measures spawn → first non-empty stdout line
(`first_event=Nms`) in the `BEVAL_STARTUP_LOG=1` line and in a stall's
detail (`first stdout line: none` for a true zero-event stall). The
timeout path still kills the process group at the configured ceiling; the
instrumentation only records when the first stdout line arrived.

**2026-10-31 — the first-line measurement now feeds the lane classifier.**
CI run 41234368868, job 124635016575 (the same run's re-run attempt
124638120782 repeats it) recorded three Go-lane stalls with a first stdout
line at 5916, 3723 and 3268 ms, then 240 s of silence; the same
prompt completed locally in 111 s and `deepseek/deepseek-flash` routed with
`DEEPSEEK_API_KEY`, so the lane — not the prompt — was degraded. The runner
still retried instead of switching: `_error_signature` collapsed every
zero-event stall to `no events`, which the provider classifier rejects. Fixed
on 2026-11-01: a stall now signs as `stall (first line <N>ms)` (lane
degradation, provider class) or `stall (no first line)` (launch/env, not a
lane class), and the three stall deaths of a run are marked
`lane-degradation-evidence:` before the `lane-switch:` record. Detail is in
`eval-harness.md` §(c).
