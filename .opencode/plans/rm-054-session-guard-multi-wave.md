---
slug: rm-054-session-guard-multi-wave
title: Scope session-guard supervision and budget to each dispatch wave
status: approved
created: 2026-12-16
revised: 2026-12-16
---

# Plan: rm-054-session-guard-multi-wave

## Goal / Approach

**Goal:** a long-lived orchestrator can supervise consecutive dispatch waves without historical failures or root-session age aborting a healthy new wave. On branch `feat/rm-054-session-guard-multi-wave`, add a process-local, inclusive event watermark that scopes both detection and the existing 45-minute budget to one wave; retain explicit abort authority and operator-controlled observe-mode lifetime as documented contracts; prove the behavior with additive red-first hermetic tests and one real two-wave run; then land the RM-054 roadmap closure in the same PR.

## Acceptance Criteria

1. **Historical waves stay out of scope.** Given a root with an old 3/5-empty reviewer wave and a later healthy wave, detection at a watermark between the waves emits no hit naming an old child, no historical `wave-failure`, and no root-age `budget-exceeded`. The new tests are additive and use an `inspect.signature` assertion before calling the new detector argument, so the pre-fix failure is an `AssertionError` naming missing `watermark_ms`, not a `TypeError` harness crash — **Verifier:** after implementation, `python3 scripts/test_session_guard.py` prints `PASS  test_watermark_ignores_historical_wave_failure`; before implementation, the same test prints `FAIL` for missing watermark support while all 29 pre-existing tests still pass.

2. **The current wave remains fully supervised, with an inclusive boundary.** Given the same historical failure plus a new 3/5-empty wave whose first child has `time_created == watermark_ms`, exactly one `wave-failure` hit fires for the new wave and its `sessions` contain only new child IDs; no old child appears in any hit. This proves the fix does not suppress wave detection and defines `>= watermark_ms`, not `>` — **Verifier:** `python3 scripts/test_session_guard.py` prints `PASS  test_watermark_retains_current_wave_failure`; the pre-fix test fails by assertion on missing `watermark_ms` without weakening the existing `test_wave_failure` ratio assertions.

3. **Production CLI defaults to a fresh per-wave watermark and exposes the scope.** When `--watermark-ms` is omitted, the guard resolves one watermark at process startup (`--fixed-now` remains the deterministic test seam), holds it constant across polls, emits it as top-level integer `watermark_ms` in `--json`, and limits JSON `nodes` to the root plus in-scope descendants. A new child at that exact watermark is included while historical siblings are absent — **Verifier:** `python3 scripts/test_session_guard.py` prints `PASS  test_default_watermark_is_reported_and_scopes_cli`; that test invokes the real CLI with an ancient root, a historical failed wave, a healthy child at fixed-now, and no explicit watermark, and asserts exit 0, `hits == []`, the exact watermark, and the scoped node IDs. On unmodified code it fails its return-code assertion because the historical abort is reported.

4. **The budget bounds supervised work, not root age.** The default remains 45 minutes, but its origin is `watermark_ms`: an ancient root (use 7,388 minutes in the fixture) with a 10-minute supervised window is clean, a 46-minute window produces one abort-class `budget-exceeded` hit whose evidence says `supervised window 46min`, and `--budget-minutes 0` disables that hit. Production `main` always passes a concrete watermark; the direct detector's `watermark_ms=None` compatibility path retains the old whole-tree/root-age behavior solely so the pre-existing unit fixtures and assertions remain unchanged — **Verifier:** `python3 scripts/test_session_guard.py` prints `PASS  test_long_lived_root_uses_wave_budget` and still prints `PASS  test_budget_exceeded`; the new test covers the clean, exceeded, and zero-disabled assertions and fails pre-fix by assertion on missing `watermark_ms`.

5. **Observe/watch/wrap lifetime and per-wave composition are explicit.** `reference/subagent-supervision.md` §5 documents: start one guard process per dispatch wave; the default watermark is the guard start and the explicit flag is for a wave dispatched just before guard startup; `--once` is one scan; observe-mode `--watch` has no natural wave-completion exit and ends on an abort-class result, an unknown root/DB result, or operator termination after terminal evidence arrives; `--wrap` supplies command-owned lifetime and exits after the wrapped command ends and its final scan, with `--watch` controlling cadence. Quiet or completed children alone never imply observe-mode exit — **Verifier:** the **Documentation contract** command block under Verification exits 0, and `python3 scripts/test_session_guard.py` still prints `PASS  test_observe_watch_rescans`.

6. **No-PID kill authority is accepted as designed, not silently changed.** A dated `2026-12-16 accept-as-designed` note in §5 states that observe mode without `--root-pid` has no mechanical kill authority: an abort-class hit writes the sentinel and run-log record, prints `ABORT-PENDING`, exits 2, and leaves the root alive. Mechanical root termination remains limited to `--wrap` or the paired `--kill-root --root-pid PID`; `--root-pid` alone grants nothing and the guard never guesses a PID with `pgrep` — **Verifier:** the **Documentation contract** block exits 0, while `python3 scripts/test_session_guard.py` prints `PASS  test_observe_mode_safety`, `PASS  test_abort_mechanics_wrap`, and `PASS  test_control_interrupt_is_a_typed_call_without_kill_authority` with their existing assertions unchanged.

7. **A real later wave is watched cleanly after a real historical failure in the same tree.** On a real root whose read-only unscoped detector output contains a pre-watermark `wave-failure` and whose root age exceeds 45 minutes, a new healthy two-child in-session wave is dispatched after the guard starts. Captured guard JSONL contains at least two clean scans naming both new child IDs, no scan names an old failed child in scoped `nodes`, no scan has verdict `abort`, both new children have non-empty terminal results, and the guard's watermark is at least 45 minutes after root creation — **Verifier:** the **Live two-wave proof** procedure and assertion block under Verification print `LIVE PASS` and save the evidence paths in `docs/roadmap-detail/RM-054.md`. If no real root satisfies the precondition, the implementer must leave RM-054 open and hand off `BLOCKED live-proof-precondition`; a fixture, a top-level run-vehicle child without `parent_id` in the tree, or a claim from launch output does not satisfy this AC.

8. **The fix lands red-first with no weakened net and passes the real gates.** The four new tests are written and run before the implementation change and produce exactly four named failures against unmodified code (29/33 cases passing); after the fix all 33 pass. No pre-existing assertion is deleted or relaxed — **Verifier:** `.scratch/session-guard/rm-054-red-first.log` contains the four named `FAIL` lines and `29/33 cases passed`; `.scratch/session-guard/rm-054-green.log` contains all four corresponding `PASS` lines and `33/33 cases passed`; `! git diff -- scripts/test_session_guard.py | grep -E '^-[^-].*assert '` succeeds; and every command in **Targeted and repository gates** exits 0.

9. **The delivering PR owns RM-054 closure.** After the live proof and green gates, the same branch/PR moves RM-054 from Now to Done with the actual full PR URL, delivery date, test totals, live root/watermark/new-child evidence, and the two documented-contract outcomes; updates `docs/roadmap-detail/RM-054.md`; adds the Triage-log entry; changes the roadmap to 41 open / 43 done of 84, `## Priority order (1–41)`, `### Now (22)`, and the Done header to 43 closed / 41 open; and retires this plan per AGENTS.md rule 4 after its durable essence is in §5 and the detail file — **Verifier:** the **Roadmap closure** assertions under Verification exit 0, `python3 scripts/check_roadmap_verbatim.py` exits 0, `git diff --check` exits 0, and the final diff contains no `.opencode/plans/rm-054-session-guard-multi-wave.md` addition.

## Files to Modify

- `scripts/session_guard.py` — add `--watermark-ms`; resolve the omitted value once at startup; scope supervised descendants by inclusive creation time; pass the same origin into detection and budget accounting; return scoped `nodes` plus top-level `watermark_ms` in JSON. Keep `watermark_ms=None` only as the direct-detector compatibility path; do not change `watch_agent` liveness/completion predicates, process-group kill mechanics, sentinel writes, or run-log emission.
- `scripts/test_session_guard.py` — add the four named red-first tests and `inspect` import; pass an explicit pre-fixture watermark in existing CLI tests whose historical fixtures must remain in scope (`test_abort_mechanics_wrap`, both runs in `test_observe_mode_safety`, and `test_observe_watch_rescans`) so their original assertions still exercise the same behavior. Use temporary sentinel/log paths for every new CLI abort case.
- `reference/subagent-supervision.md` — amend §5's launch forms, wave-scope and budget definitions, JSON scope semantics, per-wave watch/wrap lifetime contract, and dated no-PID accept-as-designed note. Preserve the mandatory-guard rule and existing exit/kill authority semantics.
- `docs/ROADMAP.md` — same-PR RM-054 Now→Done migration, Summary/Priority/Now/Done counters, full PR delivery evidence, and dated Triage-log entry required by `reference/git-workflow.md` §Roadmap closure.
- `docs/roadmap-detail/RM-054.md` — preserve the verbatim extraction and append delivery evidence: implementation summary, red/green logs and counts, repository gates, live root ID, old/new wave IDs, watermark, JSONL/assertion paths, watch-exit contract, and dated kill-authority acceptance.
- `.opencode/plans/rm-054-session-guard-multi-wave.md` — record any approved plan deviations in History during implementation, then retire the plan on the delivering branch before merge per AGENTS.md rule 4; git history is recovery.

## Scope

**Included**

- One guard process per wave with an inclusive, immutable `watermark_ms` for that process. Start the guard before dispatch for the automatic default; pass `--watermark-ms` captured immediately before dispatch when attaching slightly later. Do not infer a wave from the 60-second grouping heuristic.
- Root-plus-in-scope-descendant JSON reporting. Descendants are selected independently by `time_created >= watermark_ms`; root remains for identity and budget evidence. The existing depth cap and 60-second grouping apply only within that scoped set.
- Budget accounting from the same watermark with default 45 minutes and explicit 0-disable behavior; no persistent checkpoint or cross-process watermark state.
- Four additive hermetic tests, red-first evidence, preservation of all existing assertions, and one real two-wave proof.
- Documentation-only resolution of observe-mode watch exit/wrap composition and no-PID kill authority.
- RM-054 same-PR roadmap/detail/triage-log/counter closure and plan retirement after all evidence exists.

**Excluded**

- **RM-049:** no change to `blocking-wait` append/done gating; a completed-child blocking-wait defect remains its own row.
- **RM-047:** no redesign of `has_terminal_result`, child lifecycle, denial recency, stall/dead classification, or `scripts/watch_agent.py`; existing behavior is regression coverage only.
- **RM-044:** no run-vehicle, heartbeat, delegation-gate, observer, dispatch, or result-contract hardening.
- **RM-062:** no restart recovery, persisted watermarks, phase checkpoints, reconciliation sweep, or stronger durability guarantee.
- **RM-030:** no skill use-case inventory or inventory sweep.
- No automatic wave-completion detection or observe-mode `--watch` auto-exit, no new failure-pattern class, no PID discovery/default kill authority, no topology/depth/wave-ratio changes, no new dependency, and no CI workflow edit (the guard suite already runs in `quality-gates`).

## Schema / Type Impacts

No database, migration, generated-type, or `scripts/supervision_contract.json` change. The `session_guard.py --json` scan contract adds top-level `watermark_ms: integer`; its `nodes` array now contains the root plus descendants in the watermark scope rather than the full historical tree. Existing `hits` objects keep `pattern`, `action`, `sessions`, and `evidence`; `budget-exceeded.evidence` changes from `tree age …` to `supervised window …`. The ABORT sentinel remains exactly `pattern`, `evidence`, `sessions`, `ts`, `root_session_id`, and run-log records retain `kind=agent` / `outcome=stopped`.

## Verification

### Red-first, then implementation

1. Add only the four tests, without changing production code or existing CLI invocations, then run from the repo root:

   ```bash
   mkdir -p .scratch/session-guard
   set -o pipefail
   python3 scripts/test_session_guard.py 2>&1 | tee .scratch/session-guard/rm-054-red-first.log
   test "${PIPESTATUS[0]}" -eq 1
   grep -F '29/33 cases passed' .scratch/session-guard/rm-054-red-first.log
   for name in \
     test_watermark_ignores_historical_wave_failure \
     test_watermark_retains_current_wave_failure \
     test_long_lived_root_uses_wave_budget \
     test_default_watermark_is_reported_and_scopes_cli; do
       grep -F "FAIL  $name" .scratch/session-guard/rm-054-red-first.log
   done
   ```

   The expected red reason for the first three is missing `watermark_ms`; the CLI-default case fails because historical failure still aborts. Any collection error, `TypeError`, traceback, or failure of a pre-existing test invalidates the red-first run; fix the test harness without weakening an assertion.

2. Implement only the plan scope. In the same implementation step, add the explicit watermark arguments to the existing CLI fixtures listed in Files to Modify so they retain their original historical-tree coverage under the new production default. Then produce green evidence:

   ```bash
   set -o pipefail
   python3 scripts/test_session_guard.py 2>&1 | tee .scratch/session-guard/rm-054-green.log
   grep -F '33/33 cases passed' .scratch/session-guard/rm-054-green.log
   ! git diff -- scripts/test_session_guard.py | grep -E '^-[^-].*assert '
   ```

### Targeted and repository gates

Run these exact commands from the repo root; all must exit 0:

```bash
python3 scripts/test_session_guard.py
python3 scripts/test_watch_agent.py
python3 scripts/supervision_contract.py --check
python3 scripts/test_supervision_contract.py
python3 scripts/test_agent_dispatch.py
python3 scripts/test_dispatch_agent.py
python3 scripts/test_delegation_gate.py
python3 scripts/test_validate_delegated_result.py
python3 scripts/test_delegated_result_contract.py
python3 scripts/check_v2_surfaces.py
python3 scripts/check_roadmap_verbatim.py
python3 scripts/test_changed_files.py
python3 scripts/test_eval_report.py
python3 scripts/test_eval_workflows.py
python3 scripts/test_quarantine.py
python3 scripts/test_stall_timeout.py
python3 scripts/test_typed_evals.py
python3 skills/authoring-skills/scripts/validate_skill.py --all
python3 scripts/check_typed_evals.py --base main
git diff --check
```

After push, `gh pr checks <full-PR-URL>` must show every required check passing, including `quality-gates`, `pre-commit-check`, and `dependency-audit`. Because `scripts/**` is the harness mapping class in `reference/three-layer-gating.md`, the per-change required evaluation set is the six core default canaries, not zero evals; do not close RM-054 on local tests alone.

### Documentation contract

The implementation must include the required phrases (formatting around them may vary) so this exact check exits 0:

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
```

The accompanying prose must also state the exit-2/no-kill result, `--kill-root --root-pid` pairing, `--once` behavior, abort/unknown/operator termination paths, final scan in wrap mode, and operator termination only after terminal evidence; the phrase check does not license omitting those details.

### Live two-wave proof

This is an orchestrator/owner-coordinated live validation, not a second hermetic fixture. Use a disposable/read-only task payload and the normal delegation gate. Both new children must be real in-session children with `session_v2.parent_id` under the selected root so `enumerate_tree` can see them; do not substitute unrelated top-level sessions.

1. Select a real root with a historical failed wave and an old enough creation time. The recorded candidate is `ses_ef8102f5dffevLUPFG0feyKAX8`; availability is not assumed. Set `DB` to the actual OpenCode DB and `ROOT` to the selected root. Using the direct detector's read-only compatibility path, enumerate the tree and save unscoped hits with `budget_minutes=0`, `watermark_ms=None`, and a fixed current clock to `.scratch/session-guard/rm-054-historical.json`. Select `OLD_IDS` from a `wave-failure` hit; if none exists, stop with the AC7 precondition unmet. This direct call performs no sentinel write, run-log write, or kill.
2. Start the production guard **without** `--watermark-ms`:

   ```bash
   python3 scripts/session_guard.py --root "$ROOT" --watch 2 \
     --budget-minutes 45 --db "$DB" --json \
     > .scratch/session-guard/rm-054-live.jsonl \
     2> .scratch/session-guard/rm-054-live.stderr.log &
   GUARD_PID=$!
   ```

   Wait for the first JSON object (a condition wait, not a fixed startup sleep), read its `watermark_ms` into `WATERMARK_MS`, then dispatch two short, healthy, read-only in-session children. Record their actual IDs as `NEW_IDS`. Wait for both terminal results through the delegation observer/terminal wake, leave the guard running through at least two further clean polls, then terminate only the guard with `kill -TERM "$GUARD_PID"`; signal termination is not a guard verdict and is not reported as exit 0.
3. Save `.scratch/session-guard/rm-054-live-evidence.json` with exactly `root_id`, `old_wave_ids`, `new_wave_ids`, `watermark_ms`, `historical_hits` (absolute path), and `scan_log` (absolute path). The IDs and watermark come from the actual run, never hand-copied examples. Run this assertion block with `DB` and the evidence path:

   ```bash
   python3 - "$DB" .scratch/session-guard/rm-054-live-evidence.json <<'PY'
   import json
   import sys
   sys.path.insert(0, 'scripts')
   import session_guard as guard

   db, evidence_path = sys.argv[1:]
   ev = json.load(open(evidence_path, encoding='utf-8'))
   root = ev['root_id']
   old = set(ev['old_wave_ids'])
   new = set(ev['new_wave_ids'])
   watermark = ev['watermark_ms']
   assert len(new) == 2 and not (old & new)
   historical = json.load(open(ev['historical_hits'], encoding='utf-8'))
   assert any(h['pattern'] == 'wave-failure' and old <= set(h['sessions'])
              for h in historical), 'no real historical wave-failure'

   con = guard.connect(db)
   assert con is not None
   try:
       nodes = guard.enumerate_tree(con, root, max_depth=2)
       by_id = {n['id']: n for n in nodes}
       assert root in by_id and new <= set(by_id) and old <= set(by_id)
       assert watermark - by_id[root]['time_created'] > 45 * 60 * 1000
       assert all(by_id[sid]['time_created'] < watermark for sid in old)
       assert all(by_id[sid]['time_created'] >= watermark for sid in new)
       assert all(guard.result_text(con, sid).strip() for sid in new), \
           'a new child lacks a non-empty terminal result'
   finally:
       con.close()

   scans = [json.loads(line) for line in open(ev['scan_log'], encoding='utf-8')
            if line.strip().startswith('{')]
   scoped = [s for s in scans if s.get('root') == root
             and s.get('watermark_ms') == watermark]
   assert scoped, 'no scans from the recorded guard'
   for scan in scoped:
       node_ids = {n['id'] for n in scan['nodes']}
       assert old.isdisjoint(node_ids), 'historical child leaked into scope'
       assert scan['verdict'] != 'abort', scan['hits']
       assert not any(h['pattern'] == 'budget-exceeded' for h in scan['hits'])
   clean_new = [s for s in scoped if new <= {n['id'] for n in s['nodes']}
                and not s['hits']]
   assert len(clean_new) >= 2, 'need two clean polls supervising both new children'
   print(f"LIVE PASS root={root} watermark_ms={watermark} "
         f"old={sorted(old)} new={sorted(new)} clean_scans={len(clean_new)}")
   PY
   ```

   Paste the `LIVE PASS` line, command, DB identity (not contents), and artifact paths into the delivery detail. Failure to run this block leaves AC7 and roadmap closure open.

### Roadmap closure

After inserting the real date, PR URL, and evidence, run:

```bash
python3 - <<'PY'
from pathlib import Path
roadmap = Path('docs/ROADMAP.md').read_text(encoding='utf-8')
detail = Path('docs/roadmap-detail/RM-054.md').read_text(encoding='utf-8')
for text in ['Open 41 / done 43 of 84 rows', '## Priority order (1–41)',
             '### Now (22)', '43 closed, 41 open (84 rows)',
             '| RM-054 | Session-guard multi-wave scope, long-lived budget default, watch exit + kill-authority notes |']:
    assert text in roadmap, text
assert 'https://github.com/hierovision/ai-framework/pull/' in roadmap
assert 'RM-054 CLOSED' in roadmap
assert 'LIVE PASS' in detail
assert '2026-12-16 accept-as-designed' in detail
assert not Path('.opencode/plans/rm-054-session-guard-multi-wave.md').exists()
PY
python3 scripts/check_roadmap_verbatim.py
git diff --check
```

The roadmap row and Triage-log entry must use the actual full PR URL, not a bare number or placeholder. Existing Notes-length warnings from the roadmap checker are non-gating; new structural errors are not.

## Open Questions

1. **Watermark source:** automatic guard-start versus mandatory operator input. **Proposed default:** automatic, inclusive process-start watermark with explicit `--watermark-ms` override and one guard process per wave; this uses available session metadata and avoids guessing from the 60-second heuristic.
2. **Long-lived budget policy:** disable the budget by default versus retain a fail-fast bound. **Proposed default:** retain 45 minutes but measure from the watermark; 0 remains the explicit disable. This removes the long-lived-root penalty without removing runaway-wave protection.
3. **Stack guidance gap:** the bundled architecture skill has no stack reference for standalone Python supervision scripts. **Proposed default:** follow the existing standard-library, script-as-test-harness pattern and add no framework or dependency; this is informational and needs no separate owner decision.

## History

- 2026-12-16: initial draft grounded in current code and RM-054. Verified `detect_patterns` groups all descendants into 60-second waves and `--budget-minutes` currently defaults to 45 measured from root `time_created`; the recorded 2026-10-09/10 observation of 60.0 minutes is retained as historical incident evidence, not treated as today's default. Baseline: guard 29/29, supervision contract 0 failures, roadmap checker exit 0 with pre-existing non-gating Notes-length warnings.
- 2026-12-16: no user-facing UI — council-ux consult skipped
- 2026-12-16: owner approved the draft (watermark and budget defaults accepted); status draft → approved
- 2026-12-16: implemented per Files to Modify — `--watermark-ms`, one startup-resolved inclusive watermark (`--fixed-now` seam), scoped `nodes` + top-level integer `watermark_ms` in JSON, budget origin at the watermark with `watermark_ms=None` direct-detector compatibility preserved; §5 contracts added (wave scope, watch/wrap lifetime, 2026-12-16 no-PID accept-as-designed). Red-first evidence `.scratch/session-guard/rm-054-red-first.log`: 4 named FAILs, 29/33 cases passed; green `.scratch/session-guard/rm-054-green.log`: 33/33 cases passed; all targeted/repository gates and the documentation contract exit 0. Step 8: no user-facing UI — council-ux not consulted (no UI surface). AC7 live proof: candidate `ses_ef8102f5dffevLUPFG0feyKAX8` existed and was old enough but its read-only unscoped detection had no `wave-failure` hit (precondition unmet); selected real root `ses_09a5cb51bffe2ApLdglC6mUUK6` (historical 2/2-empty `wave-failure`, root age 222,306 min), dispatched two healthy in-session children after guard start; `LIVE PASS root=ses_09a5cb51bffe2ApLdglC6mUUK6 watermark_ms=1797455038776 old=['ses_09a51ab94ffekVYrVSTCExlzZI', 'ses_09a51b9deffeJc5gLO510NpaP6'] new=['ses_d7f54aaa4ffeBnkFBzWxy1Xg55', 'ses_d7f54ab3effeRhBTGRPLr95t31'] clean_scans=81`; evidence in `docs/roadmap-detail/RM-054.md`.
- 2026-12-16 (mechanical deviation): live V2 2.4.2 stores assistant parts in `session_part` with `session_message.data.content == []`; `scripts/session_guard.py:result_text` now falls back to the last assistant message's `session_part` text rows so the AC7 assertion reads the real child terminal result. No liveness/completion predicate, kill mechanic, sentinel, or run-log behavior changed; hermetic tests unchanged and 33/33 green.

### Follow-ups

- `scripts/opencode_v2.py` `load_parts`/`result_text` still read only inline `session_message.data.content`; live V2 2.4.2 parts live in `session_part` (guard `result_text` has an RM-054 fallback only). Live guard/watch part analysis (tool parts, reasoning, liveness) needs a dedicated V2 2.4.2 reader compatibility item — out of RM-054 scope (RM-047 boundary) and recorded for roadmap ingestion.
