---
slug: rm-054-session-guard-multi-wave
title: Prove session-guard multi-wave supervision on live OpenCode V2 storage
status: approved
created: 2026-12-17
revised: 2026-12-17
---

# Plan: rm-054-session-guard-multi-wave

## Goal / Approach

**Goal:** RM-054 supervises consecutive dispatch waves correctly against the OpenCode V2 2.4.2 storage we actually run, with no historical-wave/root-age abort and no supervision predicate blinded by fixture-only storage assumptions. Continue the existing `feat/rm-054-session-guard-multi-wave` branch and draft PR #233; retain its inclusive watermark, watermark-based budget, watch/wrap and kill-authority contracts, and same-PR closure. Teach the shared `scripts/opencode_v2.py` reader to flatten current `session_part` rows and legacy inline `session_message.data.content` into the existing `(timestamp, part)` view, fold the branch-local `session_guard.result_text` fallback back into that adapter, prove every consumer with additive red-first fixtures in both shapes, then run a fresh live two-wave proof whose assertions inspect real text/tool/terminal parts per child before updating the existing PR and roadmap closure.

## Acceptance Criteria

1. **Current V2 2.4.2 rows produce the existing flat part view.** Given assistant `session_message` rows with `data.content == []` and `session_part` rows keyed by `message_id`/`ordinal`, `opencode_v2.load_parts()` yields user/message rows plus reasoning, text, tool, and message-level `step-finish` parts in message-sequence/part-ordinal order. A normalized tool row's `data.name` becomes the existing `tool` field and its complete `state` (including `input`, `error`, and output/content fields) survives; each normalized part uses its own `time_created` and carries its own `time_updated` as `_time_updated`. Message `finish` still supplies the terminal marker after that message's parts. `opencode_v2.result_text()` returns only the final assistant message's non-empty text blocks, joined in ordinal order — **Verifier:** `python3 scripts/test_watch_agent.py` prints `PASS  test_session_part_reader_and_result_text_live_shape`; that test uses the real 2.4.2 column layout, multiple assistant messages, a reasoning row, a `name: read` tool row with `state.input.path`, final text, and `finish: stop`, and asserts exact part order, timestamps, tool state, terminal completion, and final text.

2. **Legacy inline fixtures and mixed-history sessions remain compatible, and there is one storage reader.** An assistant message with `session_part` rows uses those rows; an assistant message without them falls back to its legacy inline `content`. This selection is per message, so old and new messages in one session both load and normalized rows are never duplicated with inline blocks. A legacy database with no `session_part` table and no `time_updated` column still degrades to creation-time behavior. `session_guard.result_text` is again only a delegation to `v2.result_text`; its direct `session_part` SQL fallback is removed, while the public wrapper remains for callers — **Verifier:** the AC1 test includes legacy-plus-normalized messages and a same-message hybrid case that proves no duplication; `python3 scripts/test_watch_agent.py` still prints `PASS  test_legacy_schema_without_time_updated_column`, `PASS  test_streaming_generation_not_stalled`, and `PASS  test_true_silence_still_fires`; `python3 scripts/test_session_guard.py` passes all pre-existing inline cases; and `! grep -n 'session_part' scripts/session_guard.py` succeeds while `grep -A3 '^def result_text' scripts/session_guard.py` shows `return v2.result_text(con, session_id)`.

3. **Watchdog analyses work on normalized rows, not just terminal text.** For a normalized fixture containing repeated `shell` calls and a later call, `watch_agent.analyze_session()` reports the tool counts/targets, the identical-call loop, and the inter-tool blocking gap; its change clock comes from normalized part updates. With no terminal result, the same live-shape input still produces `STALLED` beyond the stall window and `DEAD` beyond twice that window. A finished text-producing normalized session has `has_terminal_result(...) is True`, `analysis["has_result"] is True`, no running call, and post-completion `OK` — **Verifier:** `python3 scripts/test_watch_agent.py` prints `PASS  test_session_part_watchdog_analysis_live_shape` and `PASS  test_session_part_reader_and_result_text_live_shape`; the assertions name `shell:echo hi`, a seven-second gap at `call_seconds=1`, both liveness verdicts, and per-case terminal state rather than accepting an aggregate/average result.

4. **Guard result, permission, lifecycle, wave, and watermark classification work on normalized rows.** A normalized error-state tool denial latest in an unfinished child produces `permission-auto-reject` with the denied path and no shadow `empty-result`; a genuinely quiet empty normalized child still produces `empty-result`; a quiet completed normalized child with a read tool and final text produces neither `empty-result` nor `stalled`. In a second fixture, an old failed wave before the watermark is excluded while a new 3/5-empty wave beginning exactly at the inclusive watermark produces exactly one `wave-failure` naming only the three new failed children; the ancient root does not produce a root-age budget hit inside the 45-minute supervised window — **Verifier:** `python3 scripts/test_session_guard.py` prints `PASS  test_session_part_guard_patterns_live_shape` and `PASS  test_session_part_guard_wave_live_shape`. Each test first asserts that `load_parts()` actually exposed the normalized text/tool rows, so the pre-fix code fails for the missing reader behavior rather than passing vacuously through the branch's `result_text` fallback.

5. **Completion observation and orchestrator quiescence consume normalized terminal/tool state.** A normalized child with final text plus message `finish` makes `observe_completion._child_db_state()` return `(True, True, False)`. A normalized orchestrator running-tool row blocks `orchestrator_quiescent()`; after replacement by normalized final-text/step-finish rows and two stable polls, the gate opens. No liveness vocabulary or new completion predicate is added to the observer — **Verifier:** `python3 scripts/test_observe_completion.py` prints `PASS  test_session_part_completion_observer_live_shape`, with exactly 15 `PASS` lines and no `FAIL`; `python3 scripts/test_watch_agent.py` still prints `PASS  test_step_predicate_parity_with_observer` and `PASS  test_two_surfaces_agree_on_completion`.

6. **The existing RM-054 behavior and documented authority boundaries survive the reader correction.** Historical-wave exclusion, inclusive current-wave retention, startup watermark/JSON scope, watermark-origin budget, observe/watch/wrap lifetime, no-PID accept-as-designed behavior, and explicit kill authority remain as implemented on the branch; the four original red-first tests and all other existing guard tests remain unchanged and green — **Verifier:** `python3 scripts/test_session_guard.py` prints `PASS  test_watermark_ignores_historical_wave_failure`, `PASS  test_watermark_retains_current_wave_failure`, `PASS  test_default_watermark_is_reported_and_scopes_cli`, `PASS  test_long_lived_root_uses_wave_budget`, `PASS  test_observe_watch_rescans`, `PASS  test_observe_mode_safety`, and `PASS  test_abort_mechanics_wrap`, finishing `35/35 cases passed`; the **Existing documentation contract** block under Verification exits 0.

7. **The storage correction is red-first and no existing assertion or gate is weakened.** Against the existing branch before production edits, all five new tests fail with `AssertionError` naming absent normalized-part behavior; the original branch baselines are guard 33/33, watch 24/24, and observer 14/14. After the adapter change, guard is 35/35, watch is 26/26, and observer is 15/15; every existing test assertion remains, and the targeted/repository/CI gates pass — **Verifier:** `.scratch/session-guard/rm-054-v242-baseline-{guard,watch,observe}.log` records the three baselines; `.scratch/session-guard/rm-054-v242-red-first.log` ends `EXPECTED RED 5/5` and names all five new tests; the green logs contain the totals above; `! git diff main -- scripts/test_session_guard.py scripts/test_watch_agent.py scripts/test_observe_completion.py | grep -E '^-[^-].*assert '` succeeds; and every command under **Targeted and repository gates** exits 0. A collection error, SQL error, `TypeError`, skipped new case, deleted assertion, or newly tolerated failure invalidates the evidence.

8. **A fresh live two-wave run proves real V2 2.4.2 part-level supervision.** On an actual old root with a real pre-watermark `wave-failure`, two new in-session children are dispatched after production guard startup; each performs one harmless read-tool call and finishes with exactly `ok`. For each child, the live assertion verifies an assistant message with `content == []`, stored `session_part` text and tool rows, flat text/tool/step-finish parts, read-tool input, shared and guard `result_text`, `has_terminal_result`, watchdog tool/terminal analysis, and completion-observer `(True, True, False)`. At least two guard scans containing both new children have `hits == []`; no scan includes an old failed child or aborts, and the watermark is over 45 minutes after root creation. The prior 2026-12-16 proof, which asserted terminal text through the narrow fallback, does not satisfy this AC and is re-proven rather than cited as the final evidence — **Verifier:** the **Fresh live V2 2.4.2 two-wave proof** procedure below prints `LIVE PARTS PASS` once, writes `.scratch/session-guard/rm-054-v242-live-parts.json` with a separate type/tool/terminal summary for each child, and records the line plus all artifact paths in `docs/roadmap-detail/RM-054.md`. If no real root/precondition or no eligible in-session dispatch exists, the pass stops `BLOCKED live-v242-proof-precondition` and RM-054 stays open; a fixture, unrelated top-level run, text-only fallback, or launch echo is not a substitute.

9. **The current storage contract is documented without rewriting historical ADRs.** `reference/opencode-integration.md` names `session_part`, its actual 2.4.2 columns, per-message normalized-authoritative/inline-fallback behavior, `name`→`tool` normalization, part timestamps, and message-level finish synthesis, dated as a read-only 2026-12-17 2.4.2 probe; `scripts/opencode_v2.py`'s storage comments and `watch_agent.load_parts`'s docstring agree. `reference/subagent-supervision.md` states that watchdog, guard, and completion observer consume this shared view while preserving all branch §5 contracts — **Verifier:** the **Storage documentation contract** block under Verification exits 0, `python3 scripts/check_v2_surfaces.py` exits 0, and the diff to `docs/ADRs/` is empty.

10. **The existing branch/PR carries the corrected implementation and truthful same-PR closure.** Add commits to `feat/rm-054-session-guard-multi-wave` and update draft PR https://github.com/hierovision/ai-framework/pull/233; do not create a superseding branch/PR, force-push, or merge without the owner. Preserve the 2026-12-16 evidence as a superseded attempt in the detail, replace the unmerged roadmap row/triage closure with the actual final delivery date and new live evidence, and keep the already-moved counters consistent (41 open / 43 done of 84; no second decrement). The final detail includes shared-reader tests, per-child live part summaries, the fallback's removal, and the re-proven watermark/budget/docs behavior. Stage this approved plan for implementation history, then retire it before merge after extracting its durable essence — **Verifier:** the **PR and roadmap closure** checks under Verification exit 0; `git diff --name-only main...HEAD` contains no `.opencode/plans/rm-054-session-guard-multi-wave.md`; the PR head remains `feat/rm-054-session-guard-multi-wave`; and the full PR checks, including the six-core harness evaluation selection, are green before the owner is asked to merge.

## Files to Modify

- `scripts/opencode_v2.py` — update the dated storage facts; add a shared normalized-part loader/helper used by `load_parts()` and `result_text()`; query `session_part` read-only when present, ordered by message and ordinal; preserve per-message inline fallback, message marker synthesis, legacy timestamp degradation, and the existing flat part contract. Do not change `VERSION_PIN`, migration/write functions, or add dependencies.
- `scripts/session_guard.py` — remove only the branch-local direct `session_part` text fallback and restore the thin `result_text()` delegation to the shared adapter. Retain all watermark, budget, detection, JSON, sentinel, run-log, watch/wrap, and kill mechanics from the branch.
- `scripts/watch_agent.py` — update the `load_parts()` docstring to name the shared `session_message`/`session_part` view; no liveness, completion, loop, or reporting logic change is authorized by this plan.
- `scripts/test_watch_agent.py` — add an opt-in real-2.4.2 fixture path that writes `content: []` plus actual `session_part` columns while leaving all existing inline fixture calls unchanged; add `test_session_part_reader_and_result_text_live_shape` and `test_session_part_watchdog_analysis_live_shape` with the AC1–AC3 assertions.
- `scripts/test_session_guard.py` — add the same opt-in normalized fixture capability without converting old fixtures; add `test_session_part_guard_patterns_live_shape` and `test_session_part_guard_wave_live_shape`, preserving all 33 existing tests and their assertions.
- `scripts/test_observe_completion.py` — add opt-in normalized message/part insertion for the new case only; add `test_session_part_completion_observer_live_shape`, preserving the existing 14 cases and inline helpers as their defaults.
- `reference/opencode-integration.md` — correct the current session-store section for V2 2.4.2 `session_part` and the adapter's compatibility rule; do not broaden this into unrelated stale-version cleanup.
- `reference/subagent-supervision.md` — add the shared-reader compatibility statement to the supervision surface and append the new live evidence contract while retaining every existing RM-054 §5 watermark/budget/watch/kill statement.
- `docs/ROADMAP.md` — revise the existing unmerged RM-054 Done row and triage closure to the actual final delivery date/evidence and full PR URL; retain 41 open / 43 done of 84, `## Priority order (1–41)`, `### Now (22)`, and `43 closed, 41 open (84 rows)` rather than closing the row twice.
- `docs/roadmap-detail/RM-054.md` — preserve the verbatim extraction and the prior evidence as a labelled superseded attempt; append the 2026-12-17 owner-directed re-plan, storage red/green evidence, fallback removal, fresh per-child live proof, gates, and final PR closure evidence.
- `.opencode/plans/rm-054-session-guard-multi-wave.md` — stage this approved re-plan on the resumed branch and record implementation deviations in History; delete it in the final closure commit per AGENTS.md rule 4 so no plan addition reaches the merge diff.

Inspected consumers that stay unchanged: `scripts/observe_completion.py` already delegates part loading and terminal semantics to `watch_agent`; `scripts/model_cost_window.py` reads assistant usage/tokens rather than `content` and is unaffected. Historical references in `docs/ADRs/ADR-0014-opencode-v2-upgrade.md` and `docs/roadmap-detail/RM-067.md` remain historical records, not current storage documentation.

## Scope

**Included**

- Shared, read-only compatibility for current V2 2.4.2 `session_part` rows and legacy inline assistant content in `scripts/opencode_v2.py`, including final-result text and the existing flat part view used by all three supervision consumers.
- Per-message normalized-row precedence with inline fallback; normalized `name`→`tool` mapping; complete tool `state`; per-part creation/update clocks; message-level step marker synthesis; deterministic message/ordinal ordering.
- Removal of the narrow `session_guard.result_text` storage fallback without changing its wrapper or any guard authority behavior.
- Five additive red-first tests across watch, guard, and observer, explicit preservation of every legacy fixture/assertion, and fresh live proof against real current-version text and tool parts for each new child.
- Re-validation of the original RM-054 watermark, budget, watch/wrap, no-PID, test, and same-PR closure acceptance surface rather than replacing it with a reader-only fix.
- Current storage documentation and correction of the existing unmerged PR #233/branch/roadmap closure, including plan retirement before merge.

**Excluded**

- **RM-047:** no redesign of `has_terminal_result`, child lifecycle, denial recency, wave-failure semantics, or stall/dead predicates. This plan supplies their missing current-storage input and regression-proves the existing semantics.
- **RM-049:** no change to `blocking-wait` append/done gating or its completed-child kill-vector follow-up; only prove that existing gap analysis receives normalized tool rows.
- **RM-044:** no run-vehicle, heartbeat-format/injection, delegation-gate, dispatch, or delegated-result-classification hardening.
- **RM-062:** no restart reconciliation, persisted watermark, phase checkpoint, recovery sweep, or stronger durability guarantee.
- **RM-030:** no per-skill use-case inventory or inventory sweep.
- No OpenCode upgrade/downgrade, live DB write/migration, generated-type change, new storage table, transcript export, new supervision pattern, new kill authority, automatic observe-mode exit, event-observer/TUI change, shell-versus-bash policy redesign, unrelated `reference/opencode-integration.md` version cleanup, CI workflow edit, or new roadmap row for the storage defect (the owner explicitly re-scoped it into RM-054).
- No merge to `main`; merge remains owner-initiated and squash-only.

**Same-PR roadmap/detail closure**

- The delivering branch already contains the Now→Done move. Update its evidence in place for the corrected implementation and actual final delivery date; do not move RM-054 a second time or change the 84-row total.
- Keep the roadmap row, horizon strip, priority/Now/Done counters, per-ID detail, triage log, and full PR URL mutually consistent at the merge commit per `reference/git-workflow.md` §Roadmap closure and AGENTS.md rule 6.
- Preserve the earlier attempt in `docs/roadmap-detail/RM-054.md` with the explicit limitation that its terminal-text assertion used the narrow fallback; the final `LIVE PARTS PASS` evidence is mandatory for closure.
- Retire the staged plan on the branch only after the storage contract and evidence are durable in the reference and detail files.

## Schema / Type Impacts

No database migration, live DB write, generated type, RPC, event payload, dependency, or `scripts/supervision_contract.json` change. The vendor-owned V2 2.4.2 read surface now explicitly includes `session_part(message_id, session_id, ordinal, type, call_id, time_created, time_updated, data)` alongside `session_message`; all access remains SQLite `file:…?mode=ro`.

The adapter's existing internal `(time_created_ms, part_dict)` contract is preserved. Normalized tool parts expose the already-consumed `type`, `tool`, and `state` keys, and normalized parts expose `_time_updated` when the vendor column exists. Assistant `session_message.data.finish` continues to become a message-level `step-finish`; an unfinished last assistant message retains the existing `step-start` behavior. The RM-054 `session_guard --json` additions (`watermark_ms` and scoped `nodes`) and all sentinel/run-log shapes remain unchanged from the existing branch.

## Verification

Run every command from the repository root on `feat/rm-054-session-guard-multi-wave`, with the approved plan available at `.opencode/plans/rm-054-session-guard-multi-wave.md`. Do not switch to a new branch or rewrite the pushed history.

### 1. Baseline the existing branch, then prove storage red-first

1. Confirm the branch/PR head and clean tracked tree. Run the unchanged branch suites before adding the new tests:

   ```bash
   mkdir -p .scratch/session-guard
   set -o pipefail
   python3 scripts/test_session_guard.py 2>&1 | tee .scratch/session-guard/rm-054-v242-baseline-guard.log
   python3 scripts/test_watch_agent.py 2>&1 | tee .scratch/session-guard/rm-054-v242-baseline-watch.log
   python3 scripts/test_observe_completion.py 2>&1 | tee .scratch/session-guard/rm-054-v242-baseline-observe.log
   grep -F '33/33 cases passed' .scratch/session-guard/rm-054-v242-baseline-guard.log
   grep -F 'all 24 cases passed' .scratch/session-guard/rm-054-v242-baseline-watch.log
   test "$(grep -c '^PASS  ' .scratch/session-guard/rm-054-v242-baseline-observe.log)" -eq 14
   ! grep -q '^FAIL  ' .scratch/session-guard/rm-054-v242-baseline-observe.log
   ```

2. Add only the opt-in normalized fixture helpers and the five named tests; do not edit production code or convert existing fixtures. Run this exact per-test red-first harness. Catching only `AssertionError` makes collection errors, SQL errors, and harness defects fail the proof instead of masquerading as a natural red:

   ```bash
   set -o pipefail
   python3 - <<'PY' 2>&1 | tee .scratch/session-guard/rm-054-v242-red-first.log
   import runpy

   cases = {
       'scripts/test_watch_agent.py': [
           'test_session_part_reader_and_result_text_live_shape',
           'test_session_part_watchdog_analysis_live_shape',
       ],
       'scripts/test_session_guard.py': [
           'test_session_part_guard_patterns_live_shape',
           'test_session_part_guard_wave_live_shape',
       ],
       'scripts/test_observe_completion.py': [
           'test_session_part_completion_observer_live_shape',
       ],
   }
   red = []
   for path, names in cases.items():
       namespace = runpy.run_path(path)
       for name in names:
           try:
               namespace[name]()
           except AssertionError as exc:
               red.append(name)
               print(f'EXPECTED RED {name}: {exc}')
           else:
               raise RuntimeError(f'NOT RED before implementation: {name}')
   expected = [name for names in cases.values() for name in names]
   assert red == expected, (red, expected)
   print(f'EXPECTED RED {len(red)}/{len(expected)}')
   PY
   ```

3. Implement the shared reader and fallback removal. Do not change the five tests to make them pass. Produce full green evidence:

   ```bash
   set -o pipefail
   python3 scripts/test_session_guard.py 2>&1 | tee .scratch/session-guard/rm-054-v242-green-guard.log
   python3 scripts/test_watch_agent.py 2>&1 | tee .scratch/session-guard/rm-054-v242-green-watch.log
   python3 scripts/test_observe_completion.py 2>&1 | tee .scratch/session-guard/rm-054-v242-green-observe.log
   grep -F '35/35 cases passed' .scratch/session-guard/rm-054-v242-green-guard.log
   grep -F 'all 26 cases passed' .scratch/session-guard/rm-054-v242-green-watch.log
   test "$(grep -c '^PASS  ' .scratch/session-guard/rm-054-v242-green-observe.log)" -eq 15
   ! grep -q '^FAIL  ' .scratch/session-guard/rm-054-v242-green-observe.log
   ! git diff main -- scripts/test_session_guard.py scripts/test_watch_agent.py scripts/test_observe_completion.py | grep -E '^-[^-].*assert '
   ```

### 2. Targeted and repository gates

All commands must exit 0; existing Notes-length warnings from `check_roadmap_verbatim.py` are non-gating, new structural failures are not:

```bash
python3 scripts/test_session_guard.py
python3 scripts/test_watch_agent.py
python3 scripts/test_observe_completion.py
python3 scripts/supervision_contract.py --check
python3 scripts/test_supervision_contract.py
python3 scripts/test_agent_dispatch.py
python3 scripts/test_dispatch_agent.py
python3 scripts/test_delegation_gate.py
python3 scripts/test_validate_delegated_result.py
python3 scripts/test_delegated_result_contract.py
python3 scripts/check_v2_surfaces.py
python3 scripts/test_opencode_v2_canary.py
python3 scripts/test_opencode_v2_consumer.py
python3 scripts/test_opencode_v2_post_smoke.py
python3 scripts/check_roadmap_verbatim.py
python3 scripts/test_changed_files.py
python3 scripts/test_eval_report.py
python3 scripts/test_eval_workflows.py
python3 scripts/test_quarantine.py
python3 scripts/test_stall_timeout.py
python3 scripts/test_typed_evals.py
python3 skills/authoring-skills/scripts/validate_skill.py --all
python3 scripts/check_typed_evals.py --base main
python3 scripts/opencode_upgrade.py check --pins-only
git diff --check
```

After the final push, `gh pr checks https://github.com/hierovision/ai-framework/pull/233` must show `quality-gates`, `pre-commit-check`, `dependency-audit`, and the other required checks passing. Because `scripts/**` is the harness mapping class in `reference/three-layer-gating.md`, inspect the Eval per change `plan`/`report` output and require the six core default canaries (`authoring-skills`, `designing-architecture`, `implementing-features`, `reviewing-code`, `triaging-requirements`, `writing-unit-tests`) to be selected and pass. A skipped `evals` job, zero-selection report, draft-only check shortcut, or local-only green does not satisfy closure.

### 3. Existing documentation contract

This retains the original RM-054 documentation assertions; formatting around the phrases may vary only when the full semantics remain:

```bash
python3 - <<'PY'
from pathlib import Path
text = Path('reference/subagent-supervision.md').read_text(encoding='utf-8')
required = [
    'one guard process per dispatch wave',
    '--watermark-ms',
    'inclusive',
    '--budget-minutes` measures the supervised window from the watermark (default 45; 0 disables)',
    '--watch` has no natural wave-completion exit without `--wrap',
    '--wrap` exits after the wrapped command ends',
    '2026-12-16 accept-as-designed: no `--root-pid` means no mechanical kill authority',
    'ABORT-PENDING',
    'never guesses a PID',
]
missing = [phrase for phrase in required if phrase not in text]
assert not missing, missing
PY
python3 scripts/test_session_guard.py
```

The prose must continue to state exit 2/no kill, `--kill-root --root-pid` pairing, `--once`, abort/unknown/operator termination paths, wrap's final scan, and operator termination only after terminal evidence.

### 4. Storage documentation contract

```bash
python3 - <<'PY'
from pathlib import Path
integration = Path('reference/opencode-integration.md').read_text(encoding='utf-8')
adapter = Path('scripts/opencode_v2.py').read_text(encoding='utf-8')
supervision = Path('reference/subagent-supervision.md').read_text(encoding='utf-8')
for phrase in [
    'session_part', 'message_id', 'ordinal', 'call_id', 'time_updated',
    'content', 'finish', '2026-12-17', '2.4.2', 'mode=ro',
]:
    assert phrase in integration, phrase
for phrase in ['session_part', 'content', 'step-finish']:
    assert phrase in adapter, phrase
assert 'session_part' in supervision
assert 'observe_completion.py' in supervision
assert 'watch_agent.py' in supervision
PY
test -z "$(git diff --name-only -- docs/ADRs/)"
python3 scripts/check_v2_surfaces.py
```

The review must also confirm the prose says normalized rows are authoritative per message, inline content is the fallback, `name` maps to `tool`, and no live storage write occurred; the phrase check alone is not a semantic review substitute.

### 5. Fresh live V2 2.4.2 two-wave proof

This is an orchestrator/owner-coordinated live validation on the updated branch, not a hermetic fixture and not a re-read of the old proof alone. All DB access is read-only. The only intentional writes are new OpenCode sessions from the two disposable tasks and the `.scratch/session-guard/` evidence files.

1. Confirm `opencode --version` prints `opencode v2.4.2`. Select a real root whose **post-fix** unscoped detector output contains a pre-watermark `wave-failure` and whose root age exceeds 45 minutes. The preferred candidate is the previously eligible `ses_09a5cb51bffe2ApLdglC6mUUK6`; its prior old-wave IDs were `ses_09a51ab94ffekVYrVSTCExlzZI` and `ses_09a51b9deffeJc5gLO510NpaP6`, but recompute rather than assuming they still classify. Save the direct detector's hits to `.scratch/session-guard/rm-054-v242-historical.json` using `budget_minutes=0`, `watermark_ms=None`, and the current clock. This direct call writes no sentinel/run log and kills nothing. If no real root qualifies, stop `BLOCKED live-v242-proof-precondition`.

2. Start the updated production guard without an explicit watermark and wait for its first JSON object:

   ```bash
   DB="$HOME/.local/share/opencode/opencode.db"
   ROOT='<eligible-real-root>'
   python3 scripts/session_guard.py --root "$ROOT" --watch 2 \
     --budget-minutes 45 --db "$DB" --json \
     > .scratch/session-guard/rm-054-v242-live.jsonl \
     2> .scratch/session-guard/rm-054-v242-live.stderr.log &
   GUARD_PID=$!
   ```

   Read `watermark_ms` from that first object into the evidence manifest. Do not use a fixed startup sleep or infer a wave from the 60-second grouping heuristic.

3. Through the root/orchestrator that owns the selected session, run the delegation gate for two read-only, same-working-directory consults of at most two minutes each (no external directory and no run-vehicle-only live-observation flag). The expected vehicle is `subagent`, because this AC requires real `session_v2.parent_id == ROOT`; if the gate cannot supply that vehicle, stop blocked rather than substituting a top-level run. Dispatch two fresh children after guard startup, one per child, with this bounded task and the repository's absolute path substituted:

   > Read-only RM-054 V2 storage proof. Use the `read` tool exactly once on `<repo>/docs/roadmap-detail/RM-054.md` with `offset: 1` and `limit: 1`; then reply with exactly `ok`. Do not modify files and do not call any other tool.

   Record both actual child IDs as `new_wave_ids`; never reuse the old IDs as the final proof. Wait for both terminal results through the delegation observer/terminal wake, leave the guard running through at least two further clean polls containing both children, then terminate only the guard with `kill -TERM "$GUARD_PID"`. Signal termination is not a guard verdict and is not reported as exit 0.

4. Save `.scratch/session-guard/rm-054-v242-live-evidence.json` with `root_id`, `old_wave_ids`, `new_wave_ids`, `watermark_ms`, `opencode_version`, `db_path`, and absolute `historical_hits` and `scan_log` paths. Run this assertion block with the actual DB and manifest paths and tee its output to `.scratch/session-guard/rm-054-v242-live-assertion.log`:

   ```bash
   set -o pipefail
   python3 - "$DB" .scratch/session-guard/rm-054-v242-live-evidence.json <<'PY' 2>&1 | tee .scratch/session-guard/rm-054-v242-live-assertion.log
   import json
   import os
   import sys
   import types

   sys.path.insert(0, 'scripts')
   import observe_completion as observer
   import opencode_v2 as v2
   import session_guard as guard
   import watch_agent as watch

   db, evidence_path = sys.argv[1:]
   ev = json.load(open(evidence_path, encoding='utf-8'))
   root = ev['root_id']
   old = set(ev['old_wave_ids'])
   new = set(ev['new_wave_ids'])
   watermark = ev['watermark_ms']
   assert len(new) == 2 and not (old & new)
   assert v2.version() == '2.4.2', v2.version()
   assert ev['opencode_version'] == '2.4.2', ev['opencode_version']
   historical = json.load(open(ev['historical_hits'], encoding='utf-8'))
   assert any(h['pattern'] == 'wave-failure' and old <= set(h['sessions'])
              for h in historical), 'no real historical wave-failure'

   os.environ['OPENCODE_DB_PATH'] = db
   con = guard.connect(db)
   assert con is not None
   summary = {}
   try:
       nodes = guard.enumerate_tree(con, root, max_depth=2)
       by_id = {n['id']: n for n in nodes}
       assert root in by_id and new <= set(by_id) and old <= set(by_id)
       assert watermark - by_id[root]['time_created'] > 45 * 60 * 1000
       assert all(by_id[sid]['time_created'] < watermark for sid in old)
       assert all(by_id[sid]['time_created'] >= watermark for sid in new)

       for sid in sorted(new):
           messages = con.execute(
               "SELECT id, data FROM session_message WHERE session_id=?"
               " AND type='assistant' ORDER BY seq", (sid,)).fetchall()
           assert messages, f'{sid}: no assistant messages'
           final_body = json.loads(messages[-1]['data'])
           assert final_body.get('content') == [], \
               f'{sid}: final assistant is not the live normalized shape'
           stored = con.execute(
               'SELECT message_id, ordinal, type, data FROM session_part'
               ' WHERE session_id=? ORDER BY message_id, ordinal', (sid,)).fetchall()
           stored_types = {row['type'] for row in stored}
           assert {'text', 'tool'} <= stored_types, \
               f'{sid}: stored parts lack text/tool: {stored_types}'

           parts = v2.load_parts(con, sid)
           types_seen = [part.get('type') for _ms, part in parts]
           assert {'text', 'tool', 'step-finish'} <= set(types_seen), \
               f'{sid}: flat reader types: {types_seen}'
           read_tools = [part for _ms, part in parts
                         if part.get('type') == 'tool'
                         and part.get('tool') == 'read']
           assert read_tools, f'{sid}: no normalized read tool'
           assert any((part.get('state') or {}).get('input', {}).get('path',
                       '').endswith('docs/roadmap-detail/RM-054.md')
                      for part in read_tools), f'{sid}: wrong read-tool input'
           assert v2.result_text(con, sid).strip() == 'ok', \
               f'{sid}: shared result_text mismatch'
           assert guard.result_text(con, sid).strip() == 'ok', \
               f'{sid}: guard result_text mismatch'

           analysis = watch.analyze_session(by_id[sid], parts, 300, 3)
           assert analysis['tools'].get('read', 0) >= 1, analysis['tools']
           assert not analysis['running'], analysis['running']
           assert analysis['has_result'] is True, analysis
           assert watch.has_terminal_result(parts, analysis['running']) is True
           verdict, why = watch.verdict(None, analysis, 240, 300)
           assert verdict == 'OK', (verdict, why)

           cfg = types.SimpleNamespace(
               child_session=sid, call_seconds=300, loop_repeats=3)
           observed = observer._child_db_state(cfg)
           assert observed == (True, True, False), (sid, observed)
           summary[sid] = {
               'stored_types': sorted(stored_types),
               'flat_types': sorted(set(types_seen)),
               'tools': analysis['tools'],
               'has_result': analysis['has_result'],
               'observer': observed,
           }
   finally:
       con.close()

   scans = [json.loads(line) for line in open(ev['scan_log'], encoding='utf-8')
            if line.strip().startswith('{')]
   scoped = [scan for scan in scans if scan.get('root') == root
             and scan.get('watermark_ms') == watermark]
   assert scoped, 'no scans from the recorded guard'
   for scan in scoped:
       node_ids = {node['id'] for node in scan['nodes']}
       assert old.isdisjoint(node_ids), 'historical child leaked into scope'
       assert scan['verdict'] != 'abort', scan['hits']
       assert not any(hit['pattern'] == 'budget-exceeded'
                      for hit in scan['hits']), scan['hits']
   clean_new = [scan for scan in scoped
                if new <= {node['id'] for node in scan['nodes']}
                and not scan['hits']]
   assert len(clean_new) >= 2, \
       f'need two clean polls supervising both new children: {len(clean_new)}'

   parts_path = '.scratch/session-guard/rm-054-v242-live-parts.json'
   with open(parts_path, 'w', encoding='utf-8') as fh:
       json.dump({'root_id': root, 'watermark_ms': watermark,
                  'children': summary}, fh, indent=2, sort_keys=True)
       fh.write('\n')
   print(f"LIVE PARTS PASS root={root} watermark_ms={watermark} "
         f"old={sorted(old)} new={sorted(new)} "
         f"clean_scans={len(clean_new)} parts={parts_path}")
   PY
   ```

   Every child must pass every assertion independently; one child's evidence cannot average over or hide another child's regression. Paste the one `LIVE PARTS PASS` line, command, DB/version identity (not transcript contents), historical/scan/manifest/assertion/parts paths, and per-child summaries into `docs/roadmap-detail/RM-054.md`. Retain the earlier `LIVE PASS` record only as the superseded fallback-based attempt.

### 6. PR and roadmap closure

Update the existing PR title/body to name the shared V2 2.4.2 storage correction, plan path, AC totals, red/green artifacts, and fresh live proof. Keep it draft until local and live evidence is green; mark the same PR ready for review when requesting the required checks/review, never open a replacement. After updating the detail and roadmap with the actual final date, run:

```bash
python3 - <<'PY'
from pathlib import Path
roadmap = Path('docs/ROADMAP.md').read_text(encoding='utf-8')
detail = Path('docs/roadmap-detail/RM-054.md').read_text(encoding='utf-8')
pr = 'https://github.com/hierovision/ai-framework/pull/233'
for text in ['Open 41 / done 43 of 84 rows', '## Priority order (1–41)',
             '### Now (22)', '43 closed, 41 open (84 rows)',
             '| RM-054 | Session-guard multi-wave scope, long-lived budget default, watch exit + kill-authority notes |',
             pr, 'RM-054 CLOSED']:
    assert text in roadmap, text
for text in ['LIVE PARTS PASS', 'session_part', 'narrow fallback',
             'rm-054-v242-live-parts.json', 'EXPECTED RED 5/5', pr]:
    assert text in detail, text
assert not Path('.opencode/plans/rm-054-session-guard-multi-wave.md').exists()
PY
python3 scripts/check_roadmap_verbatim.py
git diff --check
test -z "$(git diff --name-only main...HEAD -- .opencode/plans/rm-054-session-guard-multi-wave.md)"
gh pr view https://github.com/hierovision/ai-framework/pull/233 \
  --json state,headRefName,url
gh pr checks https://github.com/hierovision/ai-framework/pull/233
```

The `gh pr view` output must remain `OPEN` with head `feat/rm-054-session-guard-multi-wave`; only the owner merges. Record any review/fix cycles as additional commits on this same branch.

## Open Questions

1. **If one assistant message ever contains both inline blocks and `session_part` rows, which is authoritative?** **Proposed default:** `session_part` rows win for that message and inline blocks are used only when no normalized rows exist. This prevents duplicate events, matches the adapter's per-message compatibility boundary, and preserves old/new mixed sessions; the live probe found the two shapes disjoint today, while the AC1 hybrid fixture pins the defensive rule.
2. **Should the final live acceptance replay the two old healthy sessions or require another wave?** **Proposed default:** require a fresh two-child wave on the previously eligible real root (or another root that meets the post-fix historical-failure precondition), with one harmless read tool per child. Replaying old sessions may be supplementary evidence but cannot prove post-fix guard startup/watermark behavior or tool ingestion.
3. **Does the reader correction supersede PR #233?** **Proposed default (recommended):** no. Continue the pushed `feat/rm-054-session-guard-multi-wave` branch and existing draft PR, adding commits and correcting its unmerged closure. This preserves the valid watermark/budget work, original red-first evidence, and review history and follows `reference/git-workflow.md`'s multi-session rule; the defect is a correction within the same RM-054 feature, not a new feature identity.
4. **Stack guidance gap:** the architecture skill has no stack reference for standalone Python supervision scripts. **Proposed default:** retain the existing standard-library module/test-harness pattern and add no framework or dependency; this is informational and needs no separate owner decision beyond plan approval.

## History

- 2026-12-16: original plan drafted and approved for an inclusive process-local wave watermark, watermark-origin 45-minute budget, watch/wrap documentation, and dated no-PID acceptance. Its four tests were proven red-first (29/33 → 33/33), and the branch added the implementation plus §5 contracts.
- 2026-12-16: existing branch `feat/rm-054-session-guard-multi-wave` (`b7367a6`, then roadmap closure `0e83c0b`) and open draft PR #233 recorded a live two-wave `LIVE PASS` and moved RM-054 to Done in the unmerged diff. The original plan was retired on that branch; this re-plan preserves its history rather than treating the unmerged closure as merged fact.
- 2026-12-16 (mechanical deviation carried forward): live V2 2.4.2 stored assistant parts in `session_part` with `session_message.data.content == []`; a narrow `session_guard.result_text` fallback was added only so the old AC7 assertion could read terminal text. The shared `load_parts()`/`result_text()` reader was left inline-only and the gap was labelled follow-up/out-of-scope.
- 2026-12-17: owner rejected that scoping — "it sounds like we never properly scoped rm-054 with those considerations of the current version of opencode we're using. it needs to be re-planned and addressed properly to capture the spirit of what I'm asking for." Re-plan opened to make live-version part-level supervision and evidence part of RM-054 itself.
- 2026-12-17 research: `opencode --version` returned `opencode v2.4.2`; read-only `file:…?mode=ro` inspection confirmed the `session_part(message_id, session_id, ordinal, type, call_id, time_created, time_updated, data)` schema and only `reasoning`, `text`, and `tool` row types. Current normalized messages have empty inline content; the two prior healthy sessions each had stored reasoning/text rows, but current shared `load_parts()` exposed only `message`, `step-finish`, and `idle`, and shared `result_text()` returned `""`. Therefore the earlier AC7 terminal-text success passed only through the narrow branch fallback and is not part-level proof. The branch diff, original tests/plan, watchdog/guard/observer consumers, current docs, and PR #233 (`OPEN`, draft, mergeable) were inspected; `.opencode/agents.md` is absent, so `AGENTS.md` and the default `.opencode/plans/` convention govern.
- 2026-12-17: `council-ux consult skipped — no user-facing UI surface`.
- 2026-12-17: re-plan drafted with 10 ACs. It keeps the valid RM-054 branch work, centralizes normalized storage compatibility, adds five red-first live-shape tests (expected baselines/totals: guard 33→35, watch 24→26, observer 14→15), requires a fresh per-child `LIVE PARTS PASS`, continues the existing branch/PR, and corrects rather than double-counts its unmerged roadmap closure.
- 2026-12-17: owner approved the re-plan; status draft → approved. Defaults accepted: normalized rows win per message, fresh live two-child wave, continue branch/PR #233.
- 2026-12-17 implementation: shared `scripts/opencode_v2.py` storage reader now flattens V2 2.4.2 `session_part` rows per message (authoritative when present, inline `content` per-message fallback) with `name`→`tool`, complete `state`, per-part timestamps, and message-level `finish` markers; `result_text()` reads the final assistant message through the same reader. `scripts/session_guard.py` direct `session_part` fallback removed (`result_text` is a thin `v2.result_text` delegation); `scripts/watch_agent.py` `load_parts` docstring updated; `reference/opencode-integration.md` and `reference/subagent-supervision.md` updated. Opt-in normalized fixtures added and five named tests proved red-first (`EXPECTED RED 5/5`, each AssertionError for missing normalized behavior) before the production edit; green totals guard 35/35, watch 26/26, observer 15 PASS; all §2 targeted/repository gates, §3/§4 doc contracts, and closure checks exit 0; fresh live V2 2.4.2 two-wave proof printed `LIVE PARTS PASS` (`clean_scans=8`). No contract-breaking mismatch; no Files-to-Modify deviation.

### Follow-ups
- None — every edit stayed within `Files to Modify`; the prior narrow-fallback follow-up is closed by this pass.
