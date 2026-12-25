#!/usr/bin/env python3
"""Offline (no-model) tests for run_behavioral_eval.py (RM-002 AC1, AC2, AC4, AC7).

Run: python3 skills/authoring-skills/scripts/test_runner.py
Exit 0 = the gate fails-when-wrong and passes-when-right, and uses RM-001's
log_run.py (single source of truth).
"""
import contextlib
import importlib.util
import fnmatch
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "run_behavioral_eval.py")

spec = importlib.util.spec_from_file_location("run_behavioral_eval", RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)  # also imports RM-001's log_run (AC2)


def _hermetic_env():
    """Env without CI-mode triggers for runner subprocesses.

    GitHub Actions sets CI=true, and the runner infers ci_mode from it
    (`args.ci or AI_FRAMEWORK_FREE_TIER or CI` in run_behavioral_eval.py),
    which filters the synthetic go-tier fixtures out of the selection. These
    tests assert non-CI stub/list behaviour, so they must control the flag
    explicitly — the new CI gate (2026-09-29) exposed two that passed locally
    and failed under CI=true.
    """
    env = {k: v for k, v in os.environ.items()
           if k not in ("CI", "AI_FRAMEWORK_FREE_TIER")}
    env["BEVAL_SKIP_PREFLIGHT"] = "1"
    return env



def _make_skills_root():
    root = tempfile.mkdtemp(prefix="beval-skills-")
    # alpha: one normal eval + one deferred eval
    alpha = os.path.join(root, "alpha", "evals")
    os.makedirs(alpha)
    json.dump({
        "default_model_tier": "go",
        "evals": [
            {"id": 1, "prompt": "p", "expected_behavior": ["alpha does X", "alpha does Y"]},
            {"id": 2, "prompt": "p", "expected_behavior": ["alpha deferred Z"], "deferred": True},
        ],
    }, open(os.path.join(alpha, "evals.json"), "w"))
    # beta: one normal eval
    beta = os.path.join(root, "beta", "evals")
    os.makedirs(beta)
    json.dump({
        "evals": [{"id": 1, "prompt": "p", "expected_behavior": ["beta does W"]}],
    }, open(os.path.join(beta, "evals.json"), "w"))
    return root


def _make_marker_skills_root():
    """Skills root exercising the two-tier marker selection (RM-003 pass 4)."""
    root = tempfile.mkdtemp(prefix="beval-markers-")

    def skill(name, evals):
        d = os.path.join(root, name, "evals")
        os.makedirs(d)
        json.dump({"evals": evals}, open(os.path.join(d, "evals.json"), "w"))

    # marked default + core; a non-default sibling
    skill("auth-skill", [
        {"id": 1, "prompt": "p", "expected_behavior": ["auth one"],
         "default": True, "core": True},
        {"id": 2, "prompt": "p", "expected_behavior": ["auth two"]},
    ])
    # marked default only (not a core skill)
    skill("obs-skill", [
        {"id": 1, "prompt": "p", "expected_behavior": ["obs one"], "default": True},
        {"id": 2, "prompt": "p", "expected_behavior": ["obs two"]},
    ])
    # core only, first eval in file order
    skill("core-a", [
        {"id": 1, "prompt": "p", "expected_behavior": ["core a one"], "core": True},
        {"id": 2, "prompt": "p", "expected_behavior": ["core a two"]},
    ])
    # no markers at all -> first-eval fallback
    skill("unmarked", [
        {"id": 1, "prompt": "p", "expected_behavior": ["unmarked one"]},
        {"id": 2, "prompt": "p", "expected_behavior": ["unmarked two"]},
    ])
    return root


def _read_logs(logs_dir):
    recs = []
    if not os.path.isdir(logs_dir):
        return recs
    for fn in os.listdir(logs_dir):
        if not fn.endswith(".jsonl"):
            continue
        for line in open(os.path.join(logs_dir, fn), encoding="utf-8"):
            line = line.strip()
            if line:
                recs.append(json.loads(line))
    return recs


def test_assert_behavior():
    exp = ["A", "B"]
    assert runner.assert_behavior(exp, "A\nB") == []
    assert runner.assert_behavior(exp, "a and b here") == []  # case-insensitive
    miss = runner.assert_behavior(exp, "only A present")
    assert miss == ["B"], miss


FATAL_STREAM = (
    '{"type":"error","timestamp":1,"sessionID":"ses_test",'
    '"error":{"name":"UnknownError","data":{"message":"boom","ref":"err_x"}}}\n'
)


def test_run_eval_pass_and_fail():
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A", "B"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    try:
        passed, missing, path = runner.run_eval(e, lambda _e: "A\nB", logs_dir=d)
        assert passed and not missing
        recs = _read_logs(d)
        assert len(recs) == 1 and recs[0]["eval_pass"] is True
        assert recs[0]["outcome"] == "success"

        passed, missing, path = runner.run_eval(e, lambda _e: "only A", logs_dir=d)
        assert not passed and missing == ["B"]
        recs = _read_logs(d)
        assert recs[-1]["eval_pass"] is False
        assert recs[-1]["outcome"] == "failure"
        assert "B" in (recs[-1]["detail"] or "")
    finally:
        shutil.rmtree(d)


def test_fresh_retry_on_dead_session():
    """2026-09-28: a session that dies with no work gets a fresh-session retry.

    A dead-session stream (only an error event, e.g. provider UnknownError on
    a resumed session) cannot be recovered by resuming; the runner must
    restart in a fresh session, log the retry, and never apply this path to
    content misses.
    """
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    calls = {"n": 0}

    def stub(_e, turn=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return runner.EvalResult(raw=FATAL_STREAM)  # initial session dies
        return runner.EvalResult(raw="A")  # fresh retry succeeds

    old_cont = os.environ.get("BEVAL_MAX_CONTINUATIONS")
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "1"
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "1"
    try:
        passed, missing, _ = runner.run_eval(e, stub, logs_dir=d, sleep=lambda _s: None)
        assert passed, missing
        recs = _read_logs(d)
        assert any("fresh retry" in (r.get("detail") or "") for r in recs), recs
        assert calls["n"] == 2, calls  # dead sessions are not nudged; retried fresh
    finally:
        for k, v in (("BEVAL_MAX_CONTINUATIONS", old_cont),
                     ("BEVAL_MAX_FRESH_RETRIES", old_fresh)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(d)


CONTENT_STALL_STREAM = (
    '{"type":"tool","sessionID":"ses_two","part":{"type":"tool","tool":"read",'
    '"state":{"status":"completed","input":{"filePath":"x"}}}}\n'
    '{"type":"text","sessionID":"ses_two","part":{"type":"text","text":"working"}}\n'
)


def test_nudge_applies_to_fresh_session():
    """2026-09-28: a fresh attempt that stalls (0 writes) gets the same nudge."""
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    calls = {"n": 0}

    def stub(_e, turn=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return runner.EvalResult(raw=FATAL_STREAM)          # initial: dead
        if calls["n"] == 2:
            return runner.EvalResult(raw=CONTENT_STALL_STREAM)  # fresh: stalled
        return runner.EvalResult(raw="A")                       # nudged: done

    old_cont = os.environ.get("BEVAL_MAX_CONTINUATIONS")
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "1"
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "1"
    try:
        passed, missing, _ = runner.run_eval(e, stub, logs_dir=d)
        assert passed, missing
        recs = _read_logs(d)
        assert any("continuation" in (r.get("detail") or "") for r in recs), recs
        assert calls["n"] == 3, calls
    finally:
        for k, v in (("BEVAL_MAX_CONTINUATIONS", old_cont),
                     ("BEVAL_MAX_FRESH_RETRIES", old_fresh)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(d)


def test_all_turns_persisted_on_failure():
    """2026-09-28: every turn's stream is persisted when an eval fails."""
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()

    def stub(_e, turn=None):
        return runner.EvalResult(raw=FATAL_STREAM)

    old_cont = os.environ.get("BEVAL_MAX_CONTINUATIONS")
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "1"
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "1"
    try:
        passed, missing, _ = runner.run_eval(e, stub, logs_dir=d)
        assert not passed
        streams = sorted(os.listdir(os.path.join(d, "eval-streams")))
        assert len(streams) == 2, streams  # initial + fresh (dead -> no nudge)
        assert any("turn0-initial" in s for s in streams), streams
        assert any("turn1-fresh1" in s for s in streams), streams
    finally:
        for k, v in (("BEVAL_MAX_CONTINUATIONS", old_cont),
                     ("BEVAL_MAX_FRESH_RETRIES", old_fresh)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(d)


def test_phrases_survive_whitespace_wrapping():
    """2026-09-28: phrase checks normalize whitespace (markdown line-wraps)."""
    d = tempfile.mkdtemp()
    try:
        with open(os.path.join(d, "SKILL.md"), "w") as fh:
            fh.write("name: build\ndescription: x\n\npresent the plan's manual\n"
                     "   validation steps to the user\n")
        ctx = runner.build_context(runner.EvalResult(raw="", workdir=d))
        ok = {"artifact": [{"path": "**/SKILL.md",
                            "phrases": ["manual validation", "name:"]}]}
        assert runner.assert_expect(ok, ctx) == [], runner.assert_expect(ok, ctx)
        bad = {"artifact": [{"path": "**/SKILL.md", "phrases": ["manual sign-off"]}]}
        assert runner.assert_expect(bad, ctx), "different wording must still fail"
        assert runner.assert_text(["manual validation"],
                                  "the manual\nvalidation handoff") == []
    finally:
        shutil.rmtree(d)


def test_cli_pass_branch():
    root = _make_skills_root()
    logs = tempfile.mkdtemp()
    try:
        r = subprocess.run([sys.executable, RUNNER, "--skills-root", root,
                            "--logs-dir", logs, "--stub-output", "ALL"],
                           capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0, r.stderr
        recs = _read_logs(logs)
        assert len(recs) == 2, f"expected 2 non-deferred records, got {len(recs)}"
        assert all(x["eval_pass"] is True for x in recs)
        print("PASS  stub ALL -> exit 0, eval_pass=true for every included eval")
    finally:
        shutil.rmtree(root); shutil.rmtree(logs)


def test_cli_completeness_uses_default_logs_dir():
    """RM-021 AC2 regression: the per-change lane passes no --logs-dir; the
    completeness check must resolve the effective default, never treat the
    None argument as an empty log dir (2026-10-03 per-change false-fail)."""
    root = _make_skills_root()
    logs = tempfile.mkdtemp()
    try:
        env = _hermetic_env()
        env["OBSERVE_LOG_DIR"] = logs
        r = subprocess.run([sys.executable, RUNNER, "--skills-root", root,
                            "--stub-output", "ALL"],
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        assert "completeness check failed" not in (r.stderr or ""), r.stderr
        recs = _read_logs(logs)
        assert recs and all(x["eval_pass"] is True for x in recs), recs
        print("PASS  no --logs-dir -> completeness resolves the default, exit 0")
    finally:
        shutil.rmtree(root); shutil.rmtree(logs)


def test_cli_fail_branch():
    root = _make_skills_root()
    logs = tempfile.mkdtemp()
    try:
        r = subprocess.run([sys.executable, RUNNER, "--skills-root", root,
                            "--logs-dir", logs, "--stub-output", ":MISS:"],
                           capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode != 0, "omitting an expected behavior must fail the gate"
        recs = _read_logs(logs)
        assert recs and all(x["eval_pass"] is False for x in recs)
        print("PASS  stub :MISS: -> exit non-zero, eval_pass=false")
    finally:
        shutil.rmtree(root); shutil.rmtree(logs)


def test_deferred_excluded():
    root = _make_skills_root()
    try:
        evals = runner.load_skill_evals(root)
        included = runner.filter_evals(evals, include_deferred=False)
        ids = [(e["skill"], e["eval_id"]) for e in included]
        assert ("alpha", 2) not in ids, "deferred eval must be excluded by default"
        assert ("alpha", 1) in ids and ("beta", 1) in ids

        # --list omits the deferred eval from the runnable set, but must
        # SURFACE that deferred evals were excluded (no silent coverage drop).
        r = subprocess.run([sys.executable, RUNNER, "--list", "--skills-root", root],
                           capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0
        assert "included evals: 2" in r.stdout, r.stdout
        assert "alpha#2" not in r.stdout, "deferred eval must not be listed by default"
        assert "deferred: 1 excluded" in r.stdout, \
            "default --list must surface how many deferred evals are excluded"
        print("PASS  deferred eval excluded from default run; --list surfaces the count")
    finally:
        shutil.rmtree(root)


def test_subset_sharding():
    root = _make_skills_root()
    logs = tempfile.mkdtemp()
    try:
        # --limit 1 runs only the first included eval
        r = subprocess.run([sys.executable, RUNNER, "--list", "--skills-root", root,
                            "--limit", "1"], capture_output=True, text=True, env=_hermetic_env())
        assert "included evals: 1" in r.stdout, r.stdout
        r2 = subprocess.run([sys.executable, RUNNER, "--skills-root", root, "--logs-dir", logs,
                             "--limit", "1", "--stub-output", "ALL"],
                            capture_output=True, text=True, env=_hermetic_env())
        assert r2.returncode == 0, r2.stderr
        recs = _read_logs(logs)
        assert len(recs) == 1, f"--limit 1 must run exactly one eval, got {len(recs)}"

        # --skill beta runs only beta
        logs2 = tempfile.mkdtemp()
        try:
            r3 = subprocess.run([sys.executable, RUNNER, "--skills-root", root, "--logs-dir", logs2,
                                 "--skill", "beta", "--stub-output", "ALL"],
                                capture_output=True, text=True, env=_hermetic_env())
            assert r3.returncode == 0, r3.stderr
            recs2 = _read_logs(logs2)
            assert len(recs2) == 1 and recs2[0]["skill"] == "beta"
        finally:
            shutil.rmtree(logs2)
        print("PASS  --limit / --skill shard the run (subset skips the rest)")
    finally:
        shutil.rmtree(root); shutil.rmtree(logs)


def test_ci_free_only():
    root = tempfile.mkdtemp(prefix="beval-ci-")
    try:
        s = os.path.join(root, "s", "evals"); os.makedirs(s)
        json.dump({"evals": [
            {"id": 1, "prompt": "p", "expected_behavior": ["free ok"], "default_model_tier": "free"},
            {"id": 2, "prompt": "p", "expected_behavior": ["go skip"], "default_model_tier": "go"},
            {"id": 3, "prompt": "p", "expected_behavior": ["zen skip"], "default_model_tier": "zen"},
        ]}, open(os.path.join(s, "evals.json"), "w"))
        env = {**os.environ, "AI_FRAMEWORK_FREE_TIER": "1"}
        r = subprocess.run([sys.executable, RUNNER, "--list", "--skills-root", root],
                           capture_output=True, text=True, env=env)
        assert "tier=free" in r.stdout and "tier=go" not in r.stdout and "tier=zen" not in r.stdout, r.stdout
        logs = tempfile.mkdtemp()
        r2 = subprocess.run([sys.executable, RUNNER, "--skills-root", root, "--logs-dir", logs,
                             "--stub-output", "ALL"], capture_output=True, text=True, env=env)
        assert r2.returncode == 0, r2.stderr
        recs = _read_logs(logs)
        assert len(recs) == 1 and recs[0]["model"] == "free", recs
        print("PASS  CI mode (AI_FRAMEWORK_FREE_TIER=1) skips go/zen, runs free only")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_model_flag_and_ci_guard():
    """RM-002 AC5 live gate (2026-09-16): invoke_opencode must SELECT a model.
    opencode's environment default on a fresh CI runner is `big-pickle`
    (disabled at the gateway), so an eval without an explicit --model fails
    every assertion for an infra reason, not a regression. The command must
    carry --model <id>, and CI mode must refuse non-`*-free` models
    (Model-cost policy) and refuse to run model-less.
    """
    args = runner.opencode_run_args("/tmp/x", "prompt p",
                                    model="opencode/nemotron-3-ultra-free")
    assert args == ["run", "--standalone", "--format", "json",
                    "--model", "opencode/nemotron-3-ultra-free",
                    "prompt p"], args
    # no model -> no --model flag (opencode default; developer-local runs only)
    args2 = runner.opencode_run_args("/tmp/x", "prompt p", model=None)
    assert "--model" not in args2, args2
    # CI mode must refuse a pay-as-you-go Zen model and refuse to run model-less;
    # the zero-marginal-cost lanes (*-free, opencode-go flat-rate, the legacy
    # deepseek direct-key lane) are accepted (eval lane = Go, 2026-09-29).
    for bad in ("opencode/claude-sonnet-5", "opencode/glm-5.3"):
        try:
            runner.assert_ci_free_model(bad)
            raise SystemExit(f"assert_ci_free_model accepted {bad}")
        except ValueError:
            pass
    runner.assert_ci_free_model("opencode/nemotron-3-ultra-free")  # ok
    runner.assert_ci_free_model("opencode-go/deepseek-v4.1-flash")  # ok (eval lane)
    runner.assert_ci_free_model("deepseek/deepseek-flash")  # ok (legacy direct key)
    print("PASS  --model selects the eval model; CI mode enforces the free/Go lanes")


def test_default_marker_selection_and_fallback():
    """RM-003 AC12: --default resolves exactly one canary per skill.

    A marked skill yields its `"default": true` eval; an unmarked skill falls
    back to the first eval in file order (never empty).
    """
    root = _make_marker_skills_root()
    try:
        evals = runner.load_skill_evals(root)
        sel = runner.filter_evals(evals, default_only=True, skill="auth-skill")
        assert [(e["skill"], e["eval_id"]) for e in sel] == [("auth-skill", 1)], sel
        fallback = runner.filter_evals(evals, default_only=True, skill="unmarked")
        assert [(e["skill"], e["eval_id"]) for e in fallback] == [("unmarked", 1)], fallback
        print("PASS  --default = one canary per skill (marker, else first-eval fallback)")
    finally:
        shutil.rmtree(root)


def test_core_marker_selection():
    """RM-003 AC12: --core resolves exactly the core-marked evals."""
    root = _make_marker_skills_root()
    try:
        evals = runner.load_skill_evals(root)
        sel = runner.filter_evals(evals, core_only=True)
        got = [(e["skill"], e["eval_id"]) for e in sel]
        assert got == [("auth-skill", 1), ("core-a", 1)], got
        print("PASS  --core = exactly the core-marked evals")
    finally:
        shutil.rmtree(root)


def test_selected_path_ignores_limit():
    """RM-003 AC8/AC12: the marker-selected path ignores --limit (sharding only)."""
    root = _make_marker_skills_root()
    try:
        evals = runner.load_skill_evals(root)
        assert len(runner.filter_evals(evals, core_only=True, limit=1)) == 2
        # one per skill, despite --limit 1
        assert len(runner.filter_evals(evals, default_only=True, limit=1)) == 4
        print("PASS  --limit ignored on the --default / --core selected paths")
    finally:
        shutil.rmtree(root)


def test_cli_list_default_and_core():
    """RM-003 AC12: `--list --default` / `--list --core` list the resolved sets."""
    root = _make_marker_skills_root()
    try:
        r = subprocess.run([sys.executable, RUNNER, "--list", "--default",
                            "--skills-root", root], capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0, r.stderr
        default_lines = [l for l in r.stdout.splitlines() if "#" in l]
        assert len(default_lines) == 4, r.stdout  # one per skill (fallback included)
        r2 = subprocess.run([sys.executable, RUNNER, "--list", "--core",
                             "--skills-root", root], capture_output=True, text=True, env=_hermetic_env())
        assert r2.returncode == 0, r2.stderr
        core_lines = [l for l in r2.stdout.splitlines() if "#" in l]
        assert len(core_lines) == 2, r2.stdout
        print("PASS  --list --default / --core list the resolved selections")
    finally:
        shutil.rmtree(root)


def test_repo_core_and_default_markers():
    """RM-003 AC12: the six core skills carry core; the two canaries default."""
    skills_root = os.path.normpath(os.path.join(HERE, "..", ".."))
    evals = runner.load_skill_evals(skills_root)
    core = {e["skill"] for e in evals if e["core"]}
    assert core == {"authoring-skills", "designing-architecture",
                    "implementing-features", "reviewing-code",
                    "triaging-requirements", "writing-unit-tests"}, core
    defaults = {e["skill"] for e in evals if e["default"]}
    assert {"authoring-skills", "observing-runs"} <= defaults, defaults
    print("PASS  repo markers: six core skills carry core; authoring+observing default")


# ---------------------------------------------------------------------------
# RM-003 pass 5: typed-assertion matcher + canary fixture replay (AC20/AC21)
# ---------------------------------------------------------------------------

FIXTURE_ROOT = os.path.normpath(
    os.path.join(HERE, "..", "evals", "fixtures", "event-streams"))

CANARY_KEYS = {
    ("authoring-skills", 2),
    ("observing-runs", 1),
    ("designing-architecture", 1),
    ("implementing-features", 1),
    ("reviewing-code", 1),
    ("triaging-requirements", 1),
    ("writing-unit-tests", 1),
}


def _load_fixture(skill, eval_id):
    d = os.path.join(FIXTURE_ROOT, f"{skill}__{eval_id}")
    assert os.path.isdir(d), f"missing event-stream fixture: {d}"
    raw = open(os.path.join(d, "events.jsonl"), encoding="utf-8").read()
    return runner.EvalResult(raw=raw, workdir=d)


def test_event_stream_parse_and_final_text():
    ctx = runner.build_context(_load_fixture("observing-runs", 1))
    assert ctx["parse_error"] is None, ctx["parse_error"]
    assert "ROI guardrail" in ctx["final_text"], ctx["final_text"]
    calls = runner.extract_tool_calls(ctx["events"])
    assert calls and calls[0]["tool"] == "shell", calls
    assert "log_run.py" in calls[0]["args"]["command"], calls
    print("PASS  parse event stream -> tool calls + final text")


def test_action_predicate():
    ctx = runner.build_context(_load_fixture("observing-runs", 1))
    ok = {"action": [{"tool": "shell", "args": {"command": "*log_run.py*"}}]}
    assert runner.assert_expect(ok, ctx) == [], runner.assert_expect(ok, ctx)
    bad = {"action": [{"tool": "shell", "args": {"command": "*never-runs*"}}]}
    assert runner.assert_expect(bad, ctx), "non-matching command glob must fail"
    bad_tool = {"action": [{"tool": "edit"}]}
    assert runner.assert_expect(bad_tool, ctx), "non-matching tool must fail"
    # V1 aliases remain accepted for consumer manifests (and log the alias).
    alias = {"action": [{"tool": "bash", "args": {"command": "*log_run.py*"}}]}
    assert runner.assert_expect(alias, ctx) == [], runner.assert_expect(alias, ctx)
    print("PASS  action predicate: matches tool+arg globs, misses otherwise")


def test_artifact_predicate():
    d = tempfile.mkdtemp(prefix="beval-art-")
    try:
        os.makedirs(os.path.join(d, "src", "lib"))
        with open(os.path.join(d, "src", "lib", "offline-queue.ts"), "w") as fh:
            fh.write("export function queueSession() {}\n")
        ctx = runner.build_context(runner.EvalResult(raw="", workdir=d))
        ok = {"artifact": [{"path": "src/lib/offline-queue.ts",
                            "phrases": ["queueSession", "export"]}]}
        assert runner.assert_expect(ok, ctx) == [], runner.assert_expect(ok, ctx)
        bad = {"artifact": [{"path": "src/lib/offline-queue.ts",
                             "phrases": ["nonexistent-phrase"]}]}
        assert runner.assert_expect(bad, ctx), "missing phrase must fail"
        absent = {"artifact": [{"path": "src/lib/absent.ts", "phrases": ["x"]}]}
        assert runner.assert_expect(absent, ctx), "absent file must fail"
        globbed = {"artifact": [{"path": "**/offline-queue.ts",
                                 "phrases": ["queueSession"]}]}
        assert runner.assert_expect(globbed, ctx) == [], runner.assert_expect(globbed, ctx)
        print("PASS  artifact predicate: reads a written file + glob paths")
    finally:
        shutil.rmtree(d)


def test_artifact_hidden_file_discovered():
    """Regression (CI PR 132): `.opencode/plans/<slug>.md` is a hidden path.
    The workdir filesystem surface must discover hidden files (plain
    `glob.glob` does not), otherwise a correctly written plan reads as
    "no file matching"."""
    d = tempfile.mkdtemp(prefix="beval-art-hidden-")
    try:
        plan = os.path.join(d, ".opencode", "plans", "feat-offline-queue.md")
        os.makedirs(os.path.dirname(plan))
        with open(plan, "w", encoding="utf-8") as fh:
            fh.write("# Plan\n\n## Acceptance Criteria\n\n- works\n"
                     "## Files to Modify\n\n- src/store.ts\n")
        ctx = runner.build_context(runner.EvalResult(raw="", workdir=d))
        exact = {"artifact": [{"path": ".opencode/plans/feat-offline-queue.md",
                               "phrases": ["Acceptance Criteria",
                                           "Files to Modify"]}]}
        assert runner.assert_expect(exact, ctx) == [], runner.assert_expect(exact, ctx)
        globbed = {"artifact": [{"path": "**/*.md",
                                 "phrases": ["Acceptance Criteria"]}]}
        assert runner.assert_expect(globbed, ctx) == [], runner.assert_expect(globbed, ctx)
        print("PASS  artifact predicate discovers hidden .opencode paths")
    finally:
        shutil.rmtree(d)


def test_artifact_v2_path_event():
    """Regression (CI PR 132): V2 `edit` tool input is
    `{"path": ..., "content": ...}`. The event surface accepted only the V1
    `filePath`, so a real V2 write event matched no file."""
    stream = _tool_stream(
        "edit", path=".opencode/plans/feat-offline-queue.md",
        content="# Plan\n## Acceptance Criteria\n- works\n")
    ctx = runner.build_context(runner.EvalResult(raw=stream))
    expect = {"artifact": [{"path": ".opencode/plans/feat-offline-queue.md",
                            "phrases": ["Acceptance Criteria"]}]}
    assert runner.assert_expect(expect, ctx) == [], runner.assert_expect(expect, ctx)
    # A glob over the V2 path works too.
    globbed = {"artifact": [{"path": "**/*.md",
                             "phrases": ["Acceptance Criteria"]}]}
    assert runner.assert_expect(globbed, ctx) == [], runner.assert_expect(globbed, ctx)
    print("PASS  artifact predicate reads the V2 path event")


def test_artifact_legacy_filepath_event_still_works():
    """V1 consumer manifests emit `filePath`; the compatibility surface must
    keep matching after the V2 `path` addition."""
    stream = _tool_stream(
        "edit", filePath="src/lib/out.md",
        content="hello legacy")
    ctx = runner.build_context(runner.EvalResult(raw=stream))
    expect = {"artifact": [{"path": "src/lib/out.md", "phrases": ["hello"]}]}
    assert runner.assert_expect(expect, ctx) == [], runner.assert_expect(expect, ctx)
    print("PASS  artifact predicate keeps legacy filePath matching")


def test_text_predicate_and_expect_wins():
    # expect wins over legacy expected_behavior: the legacy phrase is absent but
    # the typed text phrase is present.
    stream = '{"type":"text","part":{"type":"text","text":"a typed phrase here"}}\n'
    ctx = runner.build_context(runner.EvalResult(raw=stream))
    e = {"expected_behavior": ["THIS LEGACY PHRASE IS ABSENT"],
         "expect": {"text": ["typed phrase"]}}
    assert runner.assert_eval(e, ctx) == [], runner.assert_eval(e, ctx)
    # Without expect, the legacy text-class path still gates.
    assert runner.assert_eval({"expected_behavior": ["typed phrase"]}, ctx) == []
    assert runner.assert_eval({"expected_behavior": ["absent"]}, ctx), \
        "legacy substring path must still fail on a miss"
    print("PASS  expect wins over legacy; legacy expected_behavior still works as text")


def test_parse_failure_fails_closed():
    e = {"expect": {"text": ["anything"]}}
    ctx = runner.build_context(runner.EvalResult(raw="not json at all\n{oops"))
    missing = runner.assert_eval(e, ctx)
    assert missing and "parse error" in missing[0], missing
    print("PASS  a malformed event stream fails closed for a typed eval")


def test_seven_canaries_replay_fixtures():
    skills_root = os.path.normpath(os.path.join(HERE, "..", ".."))
    evals = runner.load_skill_evals(skills_root)
    by_key = {runner.eval_key(e): e for e in evals}
    for skill, eval_id in sorted(CANARY_KEYS):
        key = f"{skill}#{eval_id}"
        assert key in by_key, f"missing canary {key}"
        e = by_key[key]
        assert isinstance(e.get("expect"), dict) and e["expect"], \
            f"{key} must carry a typed expect block (AC20)"
        ctx = runner.build_context(_load_fixture(skill, eval_id))
        missing = runner.assert_eval(e, ctx)
        assert missing == [], f"{key} fixture did not satisfy its expect: {missing}"
    print("PASS  all seven canaries replay their fixtures through the matcher")


def test_event_fixture_cli():
    # The --default selection resolves the manifest's `default` marker —
    # authoring-skills' canary migrated #1→#2 in RM-003 pass 6 (ADR-0004:
    # the marker is the source of truth), so the replayed fixture is the
    # canary's own harvested/synthetic stream at fixtures/event-streams/
    # authoring-skills__2.
    fixture = os.path.join(FIXTURE_ROOT, "authoring-skills__2")
    logs = tempfile.mkdtemp(prefix="beval-fix-logs-")
    try:
        r = subprocess.run(
            [sys.executable, RUNNER, "--default", "--skill", "authoring-skills",
             "--event-fixture", fixture, "--no-quarantine", "--logs-dir", logs],
            capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0, r.stdout + r.stderr
        assert "authoring-skills#2" in r.stdout and "PASS" in r.stdout, r.stdout
        recs = _read_logs(logs)
        assert recs and recs[-1]["eval_pass"] is True, recs
    finally:
        shutil.rmtree(logs, ignore_errors=True)
    # A stream that does not satisfy the canary must fail the gate.
    empty = tempfile.mkdtemp(prefix="beval-fix-empty-")
    logs2 = tempfile.mkdtemp(prefix="beval-fix-logs2-")
    try:
        with open(os.path.join(empty, "events.jsonl"), "w") as fh:
            fh.write('{"type":"text","part":{"type":"text","text":"unrelated"}}\n')
        r2 = subprocess.run(
            [sys.executable, RUNNER, "--default", "--skill", "authoring-skills",
             "--event-fixture", empty, "--no-quarantine", "--logs-dir", logs2],
            capture_output=True, text=True, env=_hermetic_env())
        assert r2.returncode == 1, r2.stdout + r2.stderr
    finally:
        shutil.rmtree(empty, ignore_errors=True)
        shutil.rmtree(logs2, ignore_errors=True)
    print("PASS  --event-fixture CLI replays a stream with no model/network")


def test_typed_stub_synthesis():
    """AC21: a typed eval passes under --stub-output ALL (stream synthesized).

    Coverage-gate expand (pass 5): the typed matcher must not make the
    hermetic stub path unusable — the stub synthesizes a matching event stream
    + artifact for a typed eval, and :MISS: still fails it.
    """
    root = tempfile.mkdtemp(prefix="beval-typed-")
    try:
        d = os.path.join(root, "typed-skill", "evals")
        os.makedirs(d)
        json.dump({"evals": [{
            "id": 1, "prompt": "p",
            "expect": {
                "action": [{"tool": "shell", "args": {"command": "*log_run.py*"}}],
                "artifact": [{"path": "**/out.md", "phrases": ["hi"]}],
                "text": ["typed text"],
            },
        }]}, open(os.path.join(d, "evals.json"), "w"))
        logs = tempfile.mkdtemp(prefix="beval-typed-logs-")
        r = subprocess.run(
            [sys.executable, RUNNER, "--skills-root", root, "--logs-dir", logs,
             "--stub-output", "ALL", "--no-quarantine"],
            capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0, r.stdout + r.stderr
        recs = _read_logs(logs)
        assert recs and all(x["eval_pass"] is True for x in recs), recs

        logs2 = tempfile.mkdtemp(prefix="beval-typed-logs2-")
        r2 = subprocess.run(
            [sys.executable, RUNNER, "--skills-root", root, "--logs-dir", logs2,
             "--stub-output", ":MISS:", "--no-quarantine"],
            capture_output=True, text=True, env=_hermetic_env())
        assert r2.returncode == 1, r2.stdout + r2.stderr
        shutil.rmtree(logs, ignore_errors=True)
        shutil.rmtree(logs2, ignore_errors=True)
        print("PASS  typed evals pass under --stub-output ALL and fail under :MISS:")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_dead_session_error_signature_in_log():
    """RM-021 (2026-09-28): a dead session's final record is outcome=error
    (infra) with the actual provider signature in `detail`, not the opaque
    "fatal stream", so infra is separable from content misses."""
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "0"
    try:
        passed, missing, _ = runner.run_eval(
            e, lambda _e, turn=None: runner.EvalResult(raw=FATAL_STREAM), logs_dir=d)
        assert not passed
        rec = _read_logs(d)[-1]
        assert rec["outcome"] == "error", rec
        assert "UnknownError" in (rec["detail"] or ""), rec["detail"]
        assert "ref=err_x" in (rec["detail"] or ""), rec["detail"]
    finally:
        if old_fresh is None:
            os.environ.pop("BEVAL_MAX_FRESH_RETRIES", None)
        else:
            os.environ["BEVAL_MAX_FRESH_RETRIES"] = old_fresh
        shutil.rmtree(d)


def test_opencode_run_args_capture_server_logs():
    """V2: `run --standalone --format json`; server-log level travels via
    OPENCODE_LOG_LEVEL in the child env, never a CLI flag."""
    args = runner.opencode_run_args("/tmp/x", "p", model="deepseek/deepseek-flash")
    assert args[:4] == ["run", "--standalone", "--format", "json"], args
    assert "--print-logs" not in args and "--log-level" not in args, args
    assert "--dir" not in args, args


def test_persist_streams_redacts_stderr_and_writes_it():
    """RM-021: the captured server-log stderr is persisted redacted — the
    diagnostic channel never writes the provider key."""
    d = tempfile.mkdtemp()
    os.environ["DEEPSEEK_API_KEY"] = "sk-secret-123"
    try:
        e = {"skill": "alpha", "eval_id": 1}
        res = runner.EvalResult(raw=FATAL_STREAM, stderr="ERROR boom key=sk-secret-123")
        runner._persist_event_streams(d, e, [("initial", res)])
        sd = os.path.join(d, "eval-streams")
        logs = [f for f in os.listdir(sd) if f.endswith("-stderr.log")]
        assert logs, os.listdir(sd)
        body = open(os.path.join(sd, logs[0]), encoding="utf-8").read()
        assert "sk-secret-123" not in body, body
        assert "***" in body, body
    finally:
        os.environ.pop("DEEPSEEK_API_KEY", None)
        shutil.rmtree(d)


def test_last_record_drives_cli_summary_class():
    """RM-021: the CLI summary reads the final run-log record so an infra death
    prints as `infra error: ...` instead of a phantom `missing:` content miss."""
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "run-x.jsonl")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"outcome": "error", "detail": "fresh retry 1"}) + "\n")
            fh.write("not json\n")
            fh.write(json.dumps({"outcome": "error",
                                 "detail": "dead session: UnknownError ref=err_z"}) + "\n")
        rec = runner._last_record(p)
        assert rec.get("outcome") == "error", rec
        assert "dead session" in (rec.get("detail") or ""), rec
        assert runner._last_record(os.path.join(d, "absent.jsonl")) == {}
    finally:
        shutil.rmtree(d)


def test_resolved_cause_and_model_resolution_detector():
    """RM-021: the wrapped `UnknownError` stream must resolve to the concrete
    cause from the captured server stderr, and the class must be detectable."""
    cause = runner._resolved_cause(
        'ts level=ERROR run=x message=failed ref=err_1 '
        'error="ProviderModelNotFoundError: Model not found: deepseek/deepseek-flash. Did you mean"')
    assert cause.startswith("ProviderModelNotFoundError: Model not found"), cause
    assert runner._resolved_cause("") == ""
    assert runner.is_model_resolution_error("dead session: UnknownError ref=err_1 (ProviderModelNotFoundError)")
    assert not runner.is_model_resolution_error("missing: text: phrase not found: 'Verdict'")
    # 2026-09-28 weekly run: dead sessions caused by an external_directory
    # auto-reject (the agent reached for a /tmp scratch dir) must also resolve.
    ansi = "\x1b[93m\x1b[1m! \x1b[0mpermission requested: external_directory (/tmp/audit-report-iIL08P/*); auto-rejecting\n"
    cause = runner._resolved_cause(ansi)
    assert cause.startswith("external_directory auto-reject (/tmp/audit-report"), cause
    assert runner.is_model_resolution_error(cause) is False


def test_model_listed_and_preflight_model():
    """RM-021: fail fast (and distinctly) when the model is not in the catalog;
    fail OPEN when the preflight itself cannot run."""
    out = "opencode/x\ndeepseek/deepseek-flash\nopencode/y\n"
    assert runner.model_listed(out, "deepseek/deepseek-flash")
    assert not runner.model_listed(out, "deepseek/deepseek-flash-x")
    original = runner.subprocess.run

    class _P:
        def __init__(self, s):
            self.stdout, self.stderr = s, ""

    try:
        runner.subprocess.run = lambda *a, **k: _P(out)
        assert runner.preflight_model("deepseek/deepseek-flash") == (True, "")
        ok, why = runner.preflight_model("nope/nope")
        assert ok is False and "nope/nope" in why, (ok, why)

        def boom(*a, **k):
            raise OSError("no binary")

        runner.subprocess.run = boom
        ok, why = runner.preflight_model("deepseek/deepseek-flash")
        assert ok is None and "skipped" in why, (ok, why)
    finally:
        runner.subprocess.run = original


def test_fresh_retry_backoff_uses_injected_sleep():
    """RM-021: a fresh retry waits (the dead class is catalog resolution; the
    immediate retries all re-hit it). The injected sleep keeps tests hermetic."""
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    delays = []
    calls = {"n": 0}

    def stub(_e, turn=None):
        calls["n"] += 1
        return runner.EvalResult(raw=FATAL_STREAM if calls["n"] == 1 else "A")

    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "1"
    try:
        passed, missing, _ = runner.run_eval(e, stub, logs_dir=d, sleep=delays.append)
        assert passed, missing
        assert delays == [float(runner.FRESH_RETRY_BACKOFF_SECONDS[0])], delays
    finally:
        if old_fresh is None:
            os.environ.pop("BEVAL_MAX_FRESH_RETRIES", None)
        else:
            os.environ["BEVAL_MAX_FRESH_RETRIES"] = old_fresh
        shutil.rmtree(d)


def test_infra_death_does_not_quarantine_but_content_miss_does():
    """RM-021: a dead session (infra) must not mark an eval flaky; a content
    miss still must."""
    d = tempfile.mkdtemp()
    qp = os.path.join(d, "quarantine.json")
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "0"
    try:
        runner.run_eval(e, lambda _e, turn=None: runner.EvalResult(raw=FATAL_STREAM),
                        logs_dir=d, quarantine_path=qp, sleep=lambda _s: None)
        assert "alpha#1" not in runner.quarantine.load(qp), runner.quarantine.load(qp)
        runner.run_eval(e, lambda _e: "xyz", logs_dir=d, quarantine_path=qp,
                        sleep=lambda _s: None)
        assert "alpha#1" in runner.quarantine.load(qp), runner.quarantine.load(qp)
    finally:
        if old_fresh is None:
            os.environ.pop("BEVAL_MAX_FRESH_RETRIES", None)
        else:
            os.environ["BEVAL_MAX_FRESH_RETRIES"] = old_fresh
        shutil.rmtree(d)


def test_eval_record_carries_measured_tokens_and_duration():
    """RM-021 (2026-09-29): a run's record carries MEASURED tokens + wall time,
    so suite cost/time projections come from evidence — never from running the
    full suite to size it. Both step-finish shapes must be counted."""
    stream = (
        '{"type":"step_finish","part":{"type":"step-finish","tokens":{"input":1200,"output":340},"cost":0.0012}}\n'
        '{"type":"step-finish","part":{"type":"step-finish","tokens":{"input":800,"output":160},"cost":0.0008}}\n'
        '{"type":"text","part":{"type":"text","text":"A"}}\n'
    )
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    try:
        def slow_stub(_e, turn=None):
            time.sleep(0.02)  # the timer must cover the model call, not just the tail
            return runner.EvalResult(raw=stream)

        passed, missing, _ = runner.run_eval(
            e, slow_stub, logs_dir=d, sleep=lambda _s: None)
        assert passed, missing
        rec = _read_logs(d)[-1]
        assert rec["tokens_in"] == 2000, rec
        assert rec["tokens_out"] == 500, rec
        assert rec["cost"] == 0.002, rec  # measured, provider-reported
        # Regression: the timer used to start AFTER get_output, so a real call's
        # wall time was ~1 ms. It must cover the invocation.
        assert rec["duration_ms"] >= 20, rec
    finally:
        shutil.rmtree(d)

def test_augment_prompt_gives_absolute_root():
    """RM-021 (2026-09-29; corrected 2026-10-04): an eval prompt must carry the
    ABSOLUTE root of the MATERIALIZED repo-layout destinations plus a
    write-only-there instruction. The raw files[] commonpath named a dir that
    does not exist (`tmp/fixtures`, not `tmp/skills/<skill>/evals/fixtures`)."""
    with tempfile.TemporaryDirectory() as root:
        skills_root = os.path.join(root, "skills")
        fx = os.path.join(skills_root, "demo", "evals", "fixtures",
                          "phasewave", "unit-duration")
        os.makedirs(os.path.join(fx, "tests"))
        for rel in ("AGENTS.md", "tests/x.test.js"):
            open(os.path.join(fx, rel), "w", encoding="utf-8").close()
        files = ["fixtures/phasewave/unit-duration/AGENTS.md",
                 "fixtures/phasewave/unit-duration/tests/x.test.js"]
        out = runner.augment_prompt("write the tests", "/tmp/beval-abc", files,
                                    skill="demo", skills_root=skills_root)
        assert ("/tmp/beval-abc/skills/demo/evals/fixtures/phasewave/"
                "unit-duration") in out, out
        assert "never write outside it" in out, out
        assert "do not read outside it" in out, out
        assert runner.augment_prompt("p", "/w", [], skill="demo",
                                     skills_root=skills_root) == "p"
        # No materialized file -> no bogus root appended.
        assert runner.augment_prompt("p", "/w", ["missing.md"], skill="demo",
                                     skills_root=skills_root) == "p"


def test_fixture_repo_rels_matches_materialized_layout():
    """RM-021 follow-up (2026-10-04): eval #4's suite imports
    ../../scripts/refine-issue.mjs; the fixture list must materialize the
    module, and the prompt root must agree with the copy (`..` entries allowed
    while contained; escapes skipped)."""
    with tempfile.TemporaryDirectory() as root:
        skills_root = os.path.join(root, "skills")
        skill_dir = os.path.join(skills_root, "demo")
        os.makedirs(os.path.join(skill_dir, "evals", "fixtures"))
        os.makedirs(os.path.join(skill_dir, "scripts"))
        open(os.path.join(skill_dir, "evals", "fixtures", "unit.test.mjs"),
             "w", encoding="utf-8").close()
        open(os.path.join(skill_dir, "scripts", "refine-issue.mjs"),
             "w", encoding="utf-8").close()
        rels = runner._fixture_repo_rels(
            "demo", ["fixtures/unit.test.mjs", "../scripts/refine-issue.mjs"],
            skills_root=skills_root)
        assert rels == ["skills/demo/evals/fixtures/unit.test.mjs",
                        "skills/demo/scripts/refine-issue.mjs"], rels
        assert runner._fixture_repo_rels(
            "demo", ["../../../../etc/passwd"], skills_root=skills_root) == []

def test_sandbox_env_scrubs_ci_paths():
    """RM-021 (2026-10-03): GITHUB_*/RUNNER_* env vars leak host paths the
    agent probed (external_directory auto-reject -> zero-write turns); the
    sandbox env must drop them while keeping the lane credentials."""
    env = {
        "PATH": "/usr/bin", "HOME": "/home/runner",
        "OPENCODE_API_KEY": "k", "OPENCODE_CONFIG_CONTENT": "{}",
        "GITHUB_WORKSPACE": "/home/runner/work/ai-framework/ai-framework",
        "GITHUB_ACTIONS": "true", "RUNNER_TEMP": "/tmp/x",
    }
    out = runner.sandbox_env(env)
    assert out["OPENCODE_API_KEY"] == "k" and out["PATH"] == "/usr/bin", out
    assert not any(k.startswith(("GITHUB_", "RUNNER_")) for k in out), out


def test_eval_timeout_override_precedence():
    """RM-021 AC6 (2026-10-03): a per-eval `timeout` wins over the env default
    (the modeling-threats#1 stall remedy); absent both, 240 s stands."""
    assert runner.eval_timeout({"timeout": 600}, {"BEVAL_TIMEOUT_SECONDS": "300"}) == 600
    assert runner.eval_timeout({}, {"BEVAL_TIMEOUT_SECONDS": "300"}) == 300
    assert runner.eval_timeout({}, {}) == 240
    assert runner.eval_timeout(None, {"BEVAL_TIMEOUT_SECONDS": "300"}) == 300


def test_capture_process_measures_first_event_ms():
    """Startup-latency instrumentation: the spawn-to-first-stdout-line time is
    measured without replacing the timeout or buffering the stream. The upper
    bound is the run timeout, not a wall-clock guess: a loaded host may take
    longer than a second to reach the first line without being broken."""
    timeout = 5
    rc, out, err, timed_out, first_ms = runner._capture_process(
        [sys.executable, "-c",
         "import sys,time; time.sleep(0.25); print('{}'); time.sleep(0.05)"],
        timeout=timeout)
    assert rc == 0 and not timed_out, (rc, timed_out, err)
    assert first_ms is not None and 150 <= first_ms <= timeout * 1000, first_ms


def test_capture_process_first_event_ms_is_none_on_zero_event_timeout():
    """A zero-event stall reports `none`, not a fabricated duration; the
    timeout still kills the process group."""
    rc, out, err, timed_out, first_ms = runner._capture_process(
        [sys.executable, "-c", "import time; time.sleep(5)"], timeout=1)
    assert timed_out is True and out == "" and first_ms is None, \
        (rc, out, err, timed_out, first_ms)
    assert not err, err


def test_capture_process_ignores_stderr_for_first_event():
    """First-event timing is about the JSON stdout stream; early stderr noise
    must not make a zero-event stall look started."""
    rc, out, err, timed_out, first_ms = runner._capture_process(
        [sys.executable, "-c",
         "import sys,time; print('diag', file=sys.stderr, flush=True); "
         "time.sleep(0.3); print('{}')"], timeout=5)
    assert rc == 0 and not timed_out, (rc, timed_out, err)
    assert "diag" in err, err
    assert first_ms is not None and first_ms >= 250, first_ms


def test_load_skill_evals_carries_timeout():
    """RM-021 (2026-10-04): the normalized eval dict must carry the per-eval
    `timeout`, or the 600 s remedy silently falls back to 240 (first CI rerun:
    the stall record still said 240 s)."""
    with tempfile.TemporaryDirectory() as root:
        d = os.path.join(root, "demo", "evals")
        os.makedirs(d)
        with open(os.path.join(d, "evals.json"), "w", encoding="utf-8") as fh:
            json.dump({"evals": [{"id": 1, "prompt": "p", "timeout": 600,
                                  "expected_behavior": ["b"]}]}, fh)
        evs = runner.load_skill_evals(root)
        assert evs and evs[0]["timeout"] == 600, evs


def _tool_stream(tool, **inp):
    return json.dumps({"type": "tool", "sessionID": "ses_test",
                       "part": {"type": "tool", "tool": tool,
                                "state": {"status": "completed", "input": inp}}}) + "\n"


def test_has_work_activity_counts_bash_writes():
    """RM-021 (2026-09-29): a turn that writes via bash IS work. Counting only
    write/edit calls misjudged such turns "0 write events" and nudged them into
    dead sessions, which were then recorded as INFRA failures."""
    def ctx(cmd):
        return runner.build_context(runner.EvalResult(raw=_tool_stream("bash", command=cmd)))
    assert runner._has_work_activity(ctx("echo hi > out.txt")), "redirect"
    assert runner._has_work_activity(ctx("cat <<'EOF' > evidence.json")), "heredoc"
    assert runner._has_work_activity(ctx("mkdir -p evidence && cp a b")), "mkdir/cp"
    assert not runner._has_work_activity(ctx("ls -la && grep -rn x .")), "read-only bash"
    w = runner.build_context(runner.EvalResult(raw=_tool_stream("write", filePath="/w/a.md")))
    assert runner._has_work_activity(w), "write tool"


def test_bash_writes_suppress_the_zero_write_nudge():
    """A turn that wrote via bash must not be nudged as a 'premature stop'."""
    e = {"skill": "alpha", "eval_id": 1, "expect": {"text": ["ZZZ"]}, "model_tier": "go"}
    stream = (_tool_stream("bash", command="echo x > f")
              + '{"type":"text","sessionID":"ses_test",'
                '"part":{"type":"text","text":"wrote it"}}\n')
    d = tempfile.mkdtemp()
    calls = {"n": 0}

    def stub(_e, turn=None):
        calls["n"] += 1
        return runner.EvalResult(raw=stream)

    try:
        passed, missing, _ = runner.run_eval(e, stub, logs_dir=d, sleep=lambda _s: None)
        assert not passed
        assert calls["n"] == 1, f"nudged a turn that did work: {calls}"
    finally:
        shutil.rmtree(d)


def test_legacy_eval_capped_at_one_nudge():
    """RM-021: a legacy eval (prose `expected_behavior`, no typed `expect`) can
    never satisfy the substring matcher — extra nudges only burn turns into dead
    sessions. Cap at one nudge."""
    e = {"skill": "alpha", "eval_id": 1,
         "expected_behavior": ["a prose sentence that will not match"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    calls = {"n": 0}

    def stub(_e, turn=None):
        calls["n"] += 1
        return runner.EvalResult(raw='{"type":"text","sessionID":"ses_test",'
                                     '"part":{"type":"text","text":"..."}}\n')

    old = os.environ.get("BEVAL_MAX_CONTINUATIONS")
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "3"
    try:
        passed, missing, _ = runner.run_eval(e, stub, logs_dir=d, sleep=lambda _s: None)
        assert not passed
        assert calls["n"] == 2, f"expected initial + exactly 1 nudge, got {calls}"
    finally:
        if old is None:
            os.environ.pop("BEVAL_MAX_CONTINUATIONS", None)
        else:
            os.environ["BEVAL_MAX_CONTINUATIONS"] = old
        shutil.rmtree(d)

def test_no_event_stall_stops_after_two_attempts():
    """RM-021 (2026-09-30): a turn with NO events is a stall; repeated attempts
    burn minutes for nothing (modeling-threats#1 stalled 4x = 16 min). At most
    two no-event turns, then bail as an infra error."""
    e = {"skill": "alpha", "eval_id": 1, "expect": {"text": ["A"]}, "model_tier": "go"}
    d = tempfile.mkdtemp()
    calls = {"n": 0}

    STALL = ("eval stall: subprocess timed out after 240s with no completion "
             "(transient; subprocess group killed)")

    def stall(_e, turn=None):
        calls["n"] += 1
        return runner.EvalResult(raw=STALL)  # no events at all

    try:
        passed, missing, _ = runner.run_eval(e, stall, logs_dir=d, sleep=lambda _s: None)
        assert not passed
        assert calls["n"] <= 3, f"stall burned {calls['n']} attempts"
        rec = _read_logs(d)[-1]
        assert rec["outcome"] == "error", rec
    finally:
        shutil.rmtree(d)


def test_fixture_copy_contained_layout():
    """RM-021 AC1: fixture paths are copied into the workdir at the repo-relative
    layout; paths that normalize outside the repo are skipped, never crashing."""
    root = tempfile.mkdtemp(prefix="beval-copy-")
    try:
        # Mirror a real repo root so dirname(dirname(skills_root)) == root.
        repo = os.path.join(root, "repo")
        skill = "observing-runs"
        evals = os.path.join(repo, "skills", skill, "evals")
        os.makedirs(evals)
        # A normal fixture under evals/
        with open(os.path.join(evals, "fixture.txt"), "w") as fh:
            fh.write("fixture")
        # A file reached via ../ (should land at skills/observing-runs/scripts/)
        scripts = os.path.join(repo, "skills", skill, "scripts")
        os.makedirs(scripts)
        with open(os.path.join(scripts, "log_run.py"), "w") as fh:
            fh.write("log_run")

        tmp = tempfile.mkdtemp(prefix="beval-tmp-")
        try:
            copied = runner._copy_fixture_files(
                tmp, skill,
                ["fixture.txt", "../scripts/log_run.py", "/tmp/escaped-eval-file.txt"],
                skills_root=os.path.join(repo, "skills"))
            # Repo-relative layout preserved under tmp
            assert os.path.isfile(os.path.join(tmp, "skills", skill, "evals", "fixture.txt")), \
                f"fixture.txt not copied: {os.listdir(tmp)}"
            assert os.path.isfile(os.path.join(tmp, "skills", skill, "scripts", "log_run.py")), \
                f"log_run.py not copied: {os.listdir(tmp)}"
            assert not os.path.exists(os.path.join(tmp, "tmp", "escaped-eval-file.txt")), \
                "path escaping repo was not skipped"
            assert copied == 2, copied
        finally:
            shutil.rmtree(tmp)
    finally:
        shutil.rmtree(root)


def test_fixture_dotfixture_source_materializes_real_name():
    """Containment (2026-11-07): a `<name>.fixture` source — kept out of
    GitHub's dependency graph — is staged under its real name inside the run
    workspace, never with the `.fixture` suffix."""
    root = tempfile.mkdtemp(prefix="beval-dotfixture-")
    try:
        repo = os.path.join(root, "repo")
        skill = "auditing-supply-chain"
        fixture = os.path.join(
            repo, "skills", skill, "evals", "fixtures", "phasewave", "demo")
        os.makedirs(fixture)
        with open(os.path.join(fixture, "package.json.fixture"), "w") as fh:
            fh.write('{"name": "demo"}')
        with open(os.path.join(fixture, "package-lock.json.fixture"), "w") as fh:
            fh.write('{"lockfileVersion": 1}')

        tmp = tempfile.mkdtemp(prefix="beval-tmp-")
        try:
            files = [
                "fixtures/phasewave/demo/package.json",
                "fixtures/phasewave/demo/package-lock.json",
            ]
            copied = runner._copy_fixture_files(
                tmp, skill, files, skills_root=os.path.join(repo, "skills"))
            assert copied == 2, copied
            for name in ("package.json", "package-lock.json"):
                dst = os.path.join(
                    tmp, "skills", skill, "evals", "fixtures", "phasewave",
                    "demo", name)
                assert os.path.isfile(dst), \
                    f"{name} not materialized: {os.listdir(os.path.dirname(dst))}"
                assert not os.path.exists(dst + ".fixture"), \
                    f"{name}.fixture leaked into the workdir"
            rels = runner._fixture_repo_rels(
                skill, files, skills_root=os.path.join(repo, "skills"))
            assert rels == [
                f"skills/{skill}/evals/fixtures/phasewave/demo/package.json",
                f"skills/{skill}/evals/fixtures/phasewave/demo/package-lock.json",
            ], rels
        finally:
            shutil.rmtree(tmp)
    finally:
        shutil.rmtree(root)


def test_crash_isolation_records_infra_and_continues():
    """RM-021 AC2: an unexpected exception in one eval is recorded as that eval's
    infra error and the runner continues; the other eval still runs."""
    root = tempfile.mkdtemp(prefix="beval-crash-")
    logs = tempfile.mkdtemp(prefix="beval-crash-logs-")
    try:
        d = os.path.join(root, "alpha", "evals")
        os.makedirs(d)
        json.dump({"evals": [
            {"id": 1, "prompt": "p", "expected_behavior": ["A"]},
        ]}, open(os.path.join(d, "evals.json"), "w"))
        d2 = os.path.join(root, "beta", "evals")
        os.makedirs(d2)
        json.dump({"evals": [
            {"id": 1, "prompt": "p", "expected_behavior": ["B"]},
        ]}, open(os.path.join(d2, "evals.json"), "w"))

        calls = {"n": 0}

        def get_output(e, turn=None):
            calls["n"] += 1
            if e["skill"] == "alpha":
                raise RuntimeError("simulated shard crash")
            return "B"

        # Directly exercise the loop behavior with a raising get_output.
        selected = runner.load_skill_evals(root)
        for e in selected:
            try:
                runner.run_eval(e, get_output, logs_dir=logs, sleep=lambda _s: None)
            except Exception as exc:
                runner._record_infra_error(e, exc, logs_dir=logs)

        recs = _read_logs(logs)
        alpha_recs = [r for r in recs if r.get("skill") == "alpha"]
        beta_recs = [r for r in recs if r.get("skill") == "beta"]
        assert alpha_recs, "alpha crash must produce a record"
        assert alpha_recs[-1]["outcome"] == "error", alpha_recs[-1]
        assert beta_recs, "beta must still run after alpha crash"
        assert beta_recs[-1]["eval_pass"] is True, beta_recs[-1]
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_completeness_assertion_names_missing_eval():
    """RM-021 AC2: before exit the runner asserts every selected eval has a final
    record and exits non-zero naming any missing key."""
    root = tempfile.mkdtemp(prefix="beval-missing-")
    logs = tempfile.mkdtemp(prefix="beval-missing-logs-")
    try:
        d = os.path.join(root, "alpha", "evals")
        os.makedirs(d)
        json.dump({"evals": [{"id": 1, "prompt": "p", "expected_behavior": ["A"]}]},
                  open(os.path.join(d, "evals.json"), "w"))
        # No records written for alpha#1.
        selected = runner.load_skill_evals(root)
        missing = runner._missing_eval_keys(selected, logs)
        assert missing == ["alpha#1"], missing
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_eval_record_carries_eval_key():
    """RM-021 AC3: every final kind=eval record carries `eval: '<skill>#<id>'`."""
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["A"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    try:
        passed, missing, _ = runner.run_eval(e, lambda _e: "A", logs_dir=d)
        assert passed, missing
        rec = _read_logs(d)[-1]
        assert rec.get("eval") == "alpha#1", rec
    finally:
        shutil.rmtree(d)


def test_stall_stderr_persisted():
    """RM-021 AC4: a timed-out invocation persists captured server stderr next to
    the synthetic stall stream."""
    e = {"skill": "alpha", "eval_id": 1, "expected_behavior": ["XYZZY_EXPECTED"], "model_tier": "go"}
    d = tempfile.mkdtemp()
    try:
        def stall_with_stderr(_e, turn=None):
            return runner.EvalResult(
                raw="eval stall: subprocess timed out after 1s with no completion",
                stderr="ERROR provider=xyz timeout")
        passed, missing, _ = runner.run_eval(e, stall_with_stderr, logs_dir=d, sleep=lambda _s: None)
        assert not passed
        sd = os.path.join(d, "eval-streams")
        assert os.path.isdir(sd), "eval-streams dir missing"
        stderr_files = [f for f in os.listdir(sd) if f.endswith("-stderr.log")]
        assert stderr_files, f"no stderr log written: {os.listdir(sd)}"
        body = open(os.path.join(sd, stderr_files[0]), encoding="utf-8").read()
        assert "provider=xyz" in body, body
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------------------
# D2 (friction-log remediation): AC1 tier-conflict warning, AC3 matcher
# message split, AC4 zero-selection diagnostics, AC5 flushed status helper.
# ---------------------------------------------------------------------------


def test_tier_conflict_warning_on_model_flag():
    """AC1/F2 (D2): a manifest `default_model_tier` that disagrees with an
    explicit `--model` prints one WARNING per SKILL naming both and stating
    the flag wins; selection proceeds on the flag. Non-CI shape only."""
    root = tempfile.mkdtemp(prefix="beval-tier-")
    try:
        d = os.path.join(root, "fpv", "evals")
        os.makedirs(d)
        json.dump({
            "default_model_tier": "free",
            "evals": [
                {"id": 1, "prompt": "p", "expected_behavior": ["a"]},
                {"id": 2, "prompt": "p", "expected_behavior": ["b"]},
            ],
        }, open(os.path.join(d, "evals.json"), "w"))
        r = subprocess.run(
            [sys.executable, RUNNER, "--list", "--skills-root", root,
             "--model", "opencode-go/deepseek-v4.1-flash"],
            capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0, r.stdout + r.stderr
        out = r.stdout
        assert "warning:" in out, out
        assert "default_model_tier='free'" in out, out
        assert "opencode-go/deepseek-v4.1-flash" in out, out
        assert "--model wins" in out, out
        # One warning per SKILL, not per eval (two evals share this skill).
        assert out.count("warning:") == 1, out
        # Selection proceeds on the flag: the evals are still listed.
        assert "included evals: 2" in out, out

        # An agreeing lane (both `free`) -> no warning.
        r2 = subprocess.run(
            [sys.executable, RUNNER, "--list", "--skills-root", root,
             "--model", "opencode/nemotron-3-ultra-free"],
            capture_output=True, text=True, env=_hermetic_env())
        assert r2.returncode == 0, r2.stdout + r2.stderr
        assert "warning:" not in r2.stdout, r2.stdout

        # CI mode owns the lane decision (assert_ci_free_model); the conflict
        # warning is non-CI only.
        env = {**_hermetic_env(), "AI_FRAMEWORK_FREE_TIER": "1"}
        r3 = subprocess.run(
            [sys.executable, RUNNER, "--list", "--skills-root", root,
             "--model", "opencode-go/deepseek-v4.1-flash"],
            capture_output=True, text=True, env=env)
        assert r3.returncode == 0, r3.stdout + r3.stderr
        assert "warning:" not in r3.stdout, r3.stdout
        print("PASS  tier conflict: one warning per skill, flag wins, non-CI only")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_artifact_miss_message_split():
    """AC3/F3e (D2): a glob that matched a file but missed phrases reports
    `artifact phrases missing: [...] (file matched: <path>)`; a true no-match
    keeps the legacy `no file matching '<glob>'` text. Both matcher surfaces
    are covered."""
    d = tempfile.mkdtemp(prefix="beval-split-")
    try:
        os.makedirs(os.path.join(d, "out"))
        with open(os.path.join(d, "out", "report.md"), "w",
                  encoding="utf-8") as fh:
            fh.write("present phrase only\n")
        ctx = runner.build_context(runner.EvalResult(raw="", workdir=d))
        entry = [{"path": "**/report.md",
                  "phrases": ["present phrase", "absent phrase"]}]
        # Surface 1: file matched the glob, phrases missed -> split message.
        miss = runner.assert_artifact(entry, ctx["workdir"])
        assert miss, miss
        assert "artifact phrases missing:" in miss[0], miss
        assert "absent phrase" in miss[0], miss
        assert "(file matched:" in miss[0], miss
        assert "no file matching" not in miss[0], miss
        # True no-match keeps the legacy text.
        absent = [{"path": "**/nope.md", "phrases": ["x"]}]
        miss2 = runner.assert_artifact(absent, ctx["workdir"])
        assert miss2 and "no file matching" in miss2[0], miss2
        # Surface 2: a write event whose filePath matches but content misses.
        # Pass no workdir so surface 1 cannot shadow the event channel.
        stream = _tool_stream("write", filePath="/w/report.md",
                              content="present phrase only")
        ctx2 = runner.build_context(runner.EvalResult(raw=stream))
        miss3 = runner.assert_artifact(entry, None, ctx2["events"])
        assert miss3 and "artifact phrases missing:" in miss3[0], miss3
        assert "/w/report.md" in miss3[0], miss3
        print("PASS  artifact miss split: phrases-missing vs no-file-matching")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_zero_selection_quarantine_diagnostics():
    """AC4/F4b (D2): an all-quarantined skill produces a decision-grade
    diagnostic naming the gate count and the re-include flag, not the bare
    `no evals selected`."""
    root = tempfile.mkdtemp(prefix="beval-zero-")
    logs = tempfile.mkdtemp(prefix="beval-zero-logs-")
    try:
        d = os.path.join(root, "facilitating-product-vision", "evals")
        os.makedirs(d)
        json.dump({"evals": [
            {"id": i, "prompt": "p", "expected_behavior": [f"e{i}"]}
            for i in range(1, 5)
        ]}, open(os.path.join(d, "evals.json"), "w"))
        q = {f"facilitating-product-vision#{i}": {
            "fail_count": 3, "status": "quarantined"} for i in range(1, 5)}
        with open(os.path.join(logs, "quarantine.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(q, fh)
        r = subprocess.run(
            [sys.executable, RUNNER, "--skills-root", root, "--logs-dir", logs],
            capture_output=True, text=True, env=_hermetic_env())
        assert r.returncode == 0, r.stdout + r.stderr
        combined = (r.stdout or "") + (r.stderr or "")
        assert "no evals selected for facilitating-product-vision" in combined, \
            combined
        assert "4 quarantined" in combined, combined
        assert "--include-quarantine" in combined, combined
        print("PASS  zero-selection diagnostic names the quarantine gate + flag")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_emit_flushes_print():
    """AC5/F5 (D2): status messaging goes through a helper that flushes
    stdout, so detached launches emit progress immediately."""
    import builtins
    calls = []
    original = builtins.print

    def spy(*a, **k):
        calls.append((a, k))

    builtins.print = spy
    try:
        runner._emit("hello")
        runner._emit("to-stderr", file=sys.stderr)
    finally:
        builtins.print = original
    assert calls, "helper must print"
    assert calls[0][0] == ("hello",), calls[0]
    assert calls[0][1].get("flush") is True, calls[0]
    assert calls[1][1].get("flush") is True, calls[1]
    assert calls[1][1].get("file") is sys.stderr, calls[1]
    print("PASS  _emit passes flush=True (stdout and explicit stderr)")


# ---------------------------------------------------------------------------
# RM-056: log-proven per-run eval lane fallback (drills)
#
# Hermetic rehearsal of RM-021's recorded incident classes via two new stub
# modes (`:FALLBACK-DRILL:`, `:EXTERNAL-REJECT:`). No model, no network.
# ---------------------------------------------------------------------------

FALLBACK_DRILL_MODEL = "deepseek/deepseek-flash"
DRILL_PRIMARY_MODEL = "opencode-go/deepseek-v4.1-flash"
# The recorded dead-stream shape whose signature resolves to the
# ProviderModelNotFoundError class (matches run 36455843309).
PROVIDER_CAUSE_STDERR = (
    'ts level=ERROR message=failed ref=err_1 '
    'error="ProviderModelNotFoundError: Model not found: '
    'opencode-go/deepseek-v4.1-flash"'
)
# RM-021's second root (2026-09-28): the external-directory auto-reject class.
EXTERNAL_REJECT_STDERR = (
    "\x1b[93m\x1b[1m! \x1b[0mpermission requested: "
    "external_directory (/tmp/audit-report-iL08P/*); auto-rejecting"
)


def _fallback_env(**extra):
    env = _hermetic_env()
    env.pop("DEEPSEEK_API_KEY", None)
    env.pop("BEVAL_FALLBACK_ENABLED", None)
    env.update(extra)
    return env


def _make_drill_root(n_evals=3, skill="drillskill"):
    root = tempfile.mkdtemp(prefix="beval-drill-")
    d = os.path.join(root, skill, "evals")
    os.makedirs(d)
    json.dump({"evals": [
        {"id": i, "prompt": "p", "expect": {"text": ["drill ok"]}}
        for i in range(1, n_evals + 1)
    ]}, open(os.path.join(d, "evals.json"), "w"))
    return root


def _lane_records(logs):
    """Return (evidence, switches, ceilings) lane records from a logs dir."""
    recs = _read_logs(logs)
    ev = [r for r in recs
          if (r.get("detail") or "").startswith("lane-degradation-evidence: ")]
    sw = [r for r in recs
          if (r.get("detail") or "").startswith("lane-switch: ")]
    ceil = [r for r in recs
            if (r.get("detail") or "").startswith("lane-fallback-ceiling: ")]
    return ev, sw, ceil


def _run_drill(root, logs, mode, env):
    return subprocess.run(
        [sys.executable, RUNNER, "--model", DRILL_PRIMARY_MODEL,
         "--skills-root", root, "--logs-dir", logs,
         "--stub-output", mode, "--no-quarantine"],
        capture_output=True, text=True, env=env)


def test_fallback_is_provider_classed_error():
    """RM-056 D1: provider-classed = model-resolution OR the dead-session
    UnknownError wrapper; the external-directory class is explicitly NOT."""
    assert runner.is_provider_classed_error(
        "dead session: UnknownError ref=err_1 "
        "(ProviderModelNotFoundError: Model not found: x)")
    assert runner.is_provider_classed_error(
        "dead session: UnknownError ref=err_1 — no work produced")
    assert not runner.is_provider_classed_error(
        "dead session: UnknownError ref=err_1 "
        "(external_directory auto-reject (/tmp/audit-report-iL08P/*))")
    assert not runner.is_provider_classed_error(
        "missing: text: phrase not found: 'Verdict'")
    print("PASS  is_provider_classed_error separates provider vs env classes")


def test_fallback_lane_model_holder():
    """RM-056 residual fix (a): the switched lane is the model ACTUALLY passed
    to `opencode run`, not merely the record's attribution — a post-switch
    record may not name the primary lane while the process still calls it."""
    state = {"active": False, "fallback_model": FALLBACK_DRILL_MODEL}
    assert runner.lane_model(state, DRILL_PRIMARY_MODEL) == DRILL_PRIMARY_MODEL
    state["active"] = True
    assert runner.lane_model(state, DRILL_PRIMARY_MODEL) == FALLBACK_DRILL_MODEL
    assert runner.lane_model(None, DRILL_PRIMARY_MODEL) == DRILL_PRIMARY_MODEL
    print("PASS  lane_model follows the per-run lane holder")


# ---------------------------------------------------------------------------
# Zero-event stall class (incident 2026-10-31, CI run 41234368868 job
# 124635016575; the re-run attempt 124638120782 repeats the same three stalls)
#
# The degraded Go lane emitted its first stdout line at 5916/3723/3268ms and
# then went silent for the whole 240s budget. `_error_signature` collapsed all
# three to the opaque "no events", which `is_provider_classed_error` rejects —
# so the run retried the dead lane instead of switching. These tests pin the
# two stall shapes and the switch they must (and must not) cause.
# ---------------------------------------------------------------------------

STALL_FIRST_LINE_RAW = (
    "eval stall: subprocess timed out after 240s with no completion "
    "(first stdout line: 5916ms; transient; subprocess group killed)")
STALL_NO_FIRST_LINE_RAW = (
    "eval stall: subprocess timed out after 240s with no completion "
    "(first stdout line: none; transient; subprocess group killed)")


def _sig(raw):
    return runner._error_signature(runner.build_context(runner.EvalResult(raw=raw)))


def test_error_signature_stall_shapes():
    """`_error_signature` names a zero-event stall from its own raw marker:
    the first-line latency when there was one, `no first line` otherwise.
    The error-event path and the truly event-less path stay unchanged."""
    assert _sig(STALL_FIRST_LINE_RAW) == "stall (first line 5916ms)", _sig(STALL_FIRST_LINE_RAW)
    assert _sig(STALL_NO_FIRST_LINE_RAW) == "stall (no first line)"
    # No stall marker, no events: the historical signature is untouched.
    assert _sig("something else entirely") == "no events"
    # The error-event path is untouched (signature still names the wrapper).
    sig = _sig(FATAL_STREAM)
    assert sig.startswith("UnknownError ref=err_x"), sig
    print("PASS  _error_signature names both stall shapes")


def test_stall_class_truth_table():
    """`is_provider_classed_error`: a stall WITH a first line is lane
    degradation (true); a stall with NO first line is launch/env (false).
    The other classes keep their verdicts — the classifier is not weakened."""
    assert runner.is_provider_classed_error("stall (first line 5916ms)")
    assert runner.is_provider_classed_error(
        "dead session: stall (first line 3268ms) — no work produced")
    assert runner.is_provider_classed_error(
        "fresh retry 1: session died with no work (stall (first line 3723ms)); "
        "restarting fresh")
    assert not runner.is_provider_classed_error("stall (no first line)")
    assert not runner.is_provider_classed_error(
        "dead session: stall (no first line) — no work produced")
    # Unchanged verdicts for the pre-existing classes.
    assert runner.is_provider_classed_error(
        "dead session: UnknownError ref=err_1 "
        "(ProviderModelNotFoundError: Model not found: x)")
    assert runner.is_provider_classed_error(
        "dead session: UnknownError ref=err_1 — no work produced")
    assert not runner.is_provider_classed_error(
        "dead session: UnknownError ref=err_1 "
        "(external_directory auto-reject (/tmp/audit-report-iL08P/*))")
    assert not runner.is_provider_classed_error(
        "missing: text: phrase not found: 'Verdict'")
    assert not runner.is_provider_classed_error("no events")
    print("PASS  stall class truth table (first line -> lane, none -> env)")


def _stall_turns(specs):
    return [(f"turn{i}", runner.EvalResult(raw=raw))
            for i, raw in enumerate(specs)]


def test_per_eval_trigger_stall_deaths():
    """Three stall deaths with a first line are a per-eval lane degradation
    (trigger true); one launch-class stall in the set makes it false — the
    per-eval path must not switch on an env failure. The death records carry
    the evidence mark and the named class."""
    state = {"active": False, "eval_deaths": 3, "degraded_evals": set(),
             "window_classes": set()}
    turns = _stall_turns([STALL_FIRST_LINE_RAW, STALL_FIRST_LINE_RAW,
                          STALL_FIRST_LINE_RAW])
    assert runner._per_eval_provider_trigger(turns, state) is True
    for _label, res in turns:
        assert runner._note_provider_death(
            state, "alpha#1", runner._error_signature(runner.build_context(res)))
    assert state["degraded_evals"] == {"alpha#1"}, state
    assert state["window_classes"] == {"lane stall"}, state
    assert state["consecutive_deaths"] == 0, state  # T1 stays model-resolution

    no_first = _stall_turns([STALL_FIRST_LINE_RAW, STALL_FIRST_LINE_RAW,
                             STALL_NO_FIRST_LINE_RAW])
    assert runner._per_eval_provider_trigger(no_first, state) is False
    # Two first-line stalls are below the three-death threshold.
    assert runner._per_eval_provider_trigger(
        _stall_turns([STALL_FIRST_LINE_RAW, STALL_FIRST_LINE_RAW]), state) is False
    print("PASS  per-eval trigger fires on three stall deaths, not on env stalls")


def test_stall_evidence_records_carry_eval_key():
    """The report's lane cover must never depend on the switch `detail` string
    surviving the 512-char cap: every marked death record names its own eval
    key (`eval` is an existing run-log field), so `lane_status` can count the
    records instead of mining a truncated string (2026-11-01 review)."""
    e = {"skill": "alpha", "eval_id": 7, "expect": {"text": ["A"]},
         "model_tier": "go"}
    d = tempfile.mkdtemp()
    lane = {"active": False, "eval_deaths": 3, "degraded_evals": set(),
            "window_classes": set(), "consecutive_deaths": 0}
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    old_cont = os.environ.get("BEVAL_MAX_CONTINUATIONS")
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "2"
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "0"
    try:
        passed, _missing, _path = runner.run_eval(
            e, lambda _e, turn=None: runner.EvalResult(raw=STALL_FIRST_LINE_RAW),
            logs_dir=d, model=DRILL_PRIMARY_MODEL, lane_state=lane,
            sleep=lambda _s: None)
        assert not passed
        marked = [rec for rec in _read_logs(d)
                  if (rec.get("detail") or "").startswith(
                      "lane-degradation-evidence: ")]
        assert len(marked) == 3, marked
        assert all(rec.get("eval") == "alpha#7" for rec in marked), marked
        assert lane["degraded_evals"] == {"alpha#7"}, lane
    finally:
        if old_fresh is None:
            os.environ.pop("BEVAL_MAX_FRESH_RETRIES", None)
        else:
            os.environ["BEVAL_MAX_FRESH_RETRIES"] = old_fresh
        if old_cont is None:
            os.environ.pop("BEVAL_MAX_CONTINUATIONS", None)
        else:
            os.environ["BEVAL_MAX_CONTINUATIONS"] = old_cont
        shutil.rmtree(d)
    print("PASS  every marked stall death record carries its eval key")


def test_stall_drill_switches_lane():
    """Run-level (:FALLBACK-DRILL: seam, `:STALL-DRILL:` mode): a single-canary
    run that stalls three times with a first stdout line switches to the
    fallback lane, marks every death record, and passes on that lane."""
    root = _make_drill_root(1)
    logs = tempfile.mkdtemp(prefix="beval-stall-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, ":STALL-DRILL:", env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        assert "lane switched for this run" in (r.stderr or ""), r.stderr
        recs = _read_logs(logs)
        ev, sw, ceil = _lane_records(logs)
        assert len(sw) == 1 and not ceil, (ev, sw, ceil)
        idx = recs.index(sw[0])
        marked = [rec for rec in recs[:idx]
                  if (rec.get("detail") or "").startswith(
                      "lane-degradation-evidence: ")]
        assert len(marked) == 3, marked  # transient + fresh + terminal death
        assert all("stall (first line " in (rec.get("detail") or "")
                   for rec in marked), marked
        assert ev, "the death records must carry lane-degradation-evidence"
        # The switch record names the stall class and the fallback lane.
        det = sw[0]["detail"]
        assert det.startswith("lane-switch: "), det
        assert (f"{DRILL_PRIMARY_MODEL} -> {FALLBACK_DRILL_MODEL}; per-run"
                in det), det
        assert "lane stall" in det, det
        assert sw[0]["model"] == FALLBACK_DRILL_MODEL, sw[0]
        # The canary actually passes on the fallback lane.
        verdicts = [rec for rec in recs[idx + 1:]
                    if rec.get("eval_pass") is not None]
        assert verdicts, "the post-switch re-attempt must produce a verdict"
        assert all(rec["model"] == FALLBACK_DRILL_MODEL for rec in verdicts), verdicts
        assert all(rec.get("eval_pass") is True for rec in verdicts), verdicts
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  :STALL-DRILL: switches the lane on three first-line stalls")


def test_stall_no_first_line_never_switches():
    """Run-level negative, red-first for the CLASSIFIER (not only the seam).

    The same stall shape WITHOUT a first stdout line is a launch/env failure.
    The test pins the three primary death records by their own signatures
    (transient, fresh, terminal), so it fails if the classification regresses
    to the old opaque `no events` AND fails if the CLI dies before writing
    any record. Sensitivity proof: flipping `is_provider_classed_error` to
    treat `stall (no first line)` as provider-classed makes this test red
    (the records gain the evidence mark and the lane switches); the classifier
    is restored before commit.
    """
    root = _make_drill_root(1)
    logs = tempfile.mkdtemp(prefix="beval-stall-nofl-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, ":STALL-NOFIRST-DRILL:", env)
        assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
        recs = _read_logs(logs)
        # The three primary-lane death records: transient retry, fresh retry,
        # terminal. Each names its own no-first-line signature.
        primary = [rec for rec in recs
                   if rec.get("model") == DRILL_PRIMARY_MODEL]
        assert len(primary) == 3, primary
        details = [(rec.get("detail") or "") for rec in primary]
        assert sum(d.startswith("transient attempt 1: ") for d in details) == 1, details
        assert sum(d.startswith("fresh retry 1: ") for d in details) == 1, details
        assert sum(d.startswith("dead session: ") for d in details) == 1, details
        assert all("stall (no first line)" in d for d in details), details
        # No evidence mark anywhere: the launch/env class never joins the
        # provider-classed window, so the runner must not claim degradation.
        assert not [rec for rec in recs
                    if (rec.get("detail") or "").startswith(
                        "lane-degradation-evidence: ")], recs
        ev, sw, ceil = _lane_records(logs)
        assert not ev and not sw and not ceil, (ev, sw, ceil)
        assert not any(rec.get("model") == FALLBACK_DRILL_MODEL
                       for rec in recs)
        # The terminal record is the honest red verdict, not a silent pass.
        terminal = [rec for rec in primary
                    if (rec.get("detail") or "").startswith("dead session: ")]
        assert terminal and terminal[0]["outcome"] == "error", primary
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  a no-first-line stall keeps its signature and never switches")


def test_fallback_drill_switch_and_marking():
    """RM-056 AC1/AC2: >=3 terminal provider deaths -> ONE evidence record then
    ONE switch record (in order, kind=eval/eval_pass=None); every post-switch
    verdict is lane-attributed to the fallback model; one switch maximum."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-drill-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, ":FALLBACK-DRILL:", env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        recs = _read_logs(logs)
        ev, sw, ceil = _lane_records(logs)
        assert len(sw) == 1 and not ceil, (ev, sw, ceil)
        idx_sw = recs.index(sw[0])
        # >=3 provider-classed death records BEFORE the switch — the
        # verdict-less fresh-retry deaths count toward the consecutive-death
        # threshold (RM-056 residual fix) — each carrying the evidence mark.
        before = [rec for rec in recs[:idx_sw]
                  if runner.is_provider_classed_error(rec.get("detail"))]
        assert len(before) >= 3, before
        assert all((rec.get("detail") or "").startswith(
            "lane-degradation-evidence: ") for rec in before), before
        assert sw[0]["kind"] == "eval" and sw[0]["eval_pass"] is None, sw[0]
        assert sw[0]["model"] == FALLBACK_DRILL_MODEL, sw[0]
        # Every post-switch final verdict is attributed to the fallback lane.
        post = [rec for rec in recs[idx_sw + 1:] if rec.get("eval_pass") is not None]
        assert post, "fallback re-attempts must produce final verdicts"
        assert all(rec["model"] == FALLBACK_DRILL_MODEL for rec in post), post
        assert all(rec.get("eval_pass") is True for rec in post), post
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_fallback_disabled_exits_three():
    """RM-056 AC3a: without the opt-in flag, a drill records zero switch records
    and stops at 3 consecutive deaths with exit 3 (today's behavior + evidence)."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-drill-off-logs-")
    env = _fallback_env()
    try:
        r = _run_drill(root, logs, ":FALLBACK-DRILL:", env)
        assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
        ev, sw, ceil = _lane_records(logs)
        assert not sw and not ceil, (sw, ceil)
        # degradation is still proven in the log: every window death carries
        # the evidence mark (RM-056 residual fix b).
        assert ev and all((rec.get("detail") or "").startswith(
            "lane-degradation-evidence: ") for rec in ev), ev
        assert not any(rec.get("model") == FALLBACK_DRILL_MODEL
                       for rec in _read_logs(logs)), "no fallback verdicts when disabled"
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_fallback_enabled_no_key_unavailable():
    """RM-056 AC3b: flag set but no DEEPSEEK_API_KEY -> the runner says so on
    stderr, still records evidence, exits 3, runs no fallback eval."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-drill-nokey-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1")
    try:
        r = _run_drill(root, logs, ":FALLBACK-DRILL:", env)
        assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
        assert ("lane-fallback-unavailable: DEEPSEEK_API_KEY not set"
                in (r.stderr or "")), r.stderr
        ev, sw, ceil = _lane_records(logs)
        assert ev and not sw and not ceil, (ev, sw, ceil)
        assert all((rec.get("detail") or "").startswith(
            "lane-degradation-evidence: ") for rec in ev), ev
        assert not any(rec.get("model") == FALLBACK_DRILL_MODEL
                       for rec in _read_logs(logs))
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_external_reject_never_switches():
    """RM-056 AC4: the external-directory auto-reject class never triggers —
    zero lane records; the run terminates red as today."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-reject-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test",
                        BEVAL_MAX_FRESH_RETRIES="0")
    try:
        r = _run_drill(root, logs, ":EXTERNAL-REJECT:", env)
        assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
        ev, sw, ceil = _lane_records(logs)
        assert not ev and not sw and not ceil, (ev, sw, ceil)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_fallback_primary_healthy_records_no_lane():
    """RM-056 AC11 + AC5: an enabled run with NO degradation stays on the
    primary lane (zero lane records, no fallback model) — including a second
    fresh process (per-run scope, never a re-bind)."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-healthy-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, "ALL", env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        ev, sw, ceil = _lane_records(logs)
        assert not ev and not sw and not ceil, (ev, sw, ceil)
        recs = _read_logs(logs)
        assert recs and all(rec.get("model") != FALLBACK_DRILL_MODEL
                            for rec in recs), recs
        # Second process on a fresh logs dir still starts on the primary lane.
        logs2 = tempfile.mkdtemp(prefix="beval-healthy-logs2-")
        try:
            r2 = _run_drill(root, logs2, "ALL", env)
            assert r2.returncode == 0, (r2.returncode, r2.stdout, r2.stderr)
            ev2, sw2, _ = _lane_records(logs2)
            assert not ev2 and not sw2, (ev2, sw2)
            assert all(rec.get("model") != FALLBACK_DRILL_MODEL
                       for rec in _read_logs(logs2))
        finally:
            shutil.rmtree(logs2, ignore_errors=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_fallback_ceiling_stops_with_exit_four():
    """RM-056 AC9: crossing BEVAL_FALLBACK_RUN_CEILING_USD writes a
    lane-fallback-ceiling record naming the deferred remainder and exits 4,
    with no further fallback re-attempts started."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-ceiling-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test",
                        BEVAL_FALLBACK_RUN_CEILING_USD="0.01")
    try:
        r = _run_drill(root, logs, ":FALLBACK-DRILL:", env)
        assert r.returncode == 4, (r.returncode, r.stdout, r.stderr)
        ev, sw, ceil = _lane_records(logs)
        assert len(sw) == 1 and len(ceil) == 1, (sw, ceil)
        assert "deferred remainder" in (ceil[0].get("detail") or ""), ceil[0]
        fallback_verdicts = [rec for rec in _read_logs(logs)
                             if rec.get("model") == FALLBACK_DRILL_MODEL
                             and rec.get("eval_pass") is not None]
        assert len(fallback_verdicts) == 1, fallback_verdicts
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_fallback_per_eval_single_canary():
    """RM-056 D1 per-eval path: a single-canary run whose only eval dies with
    >=3 provider-classed dead turns switches and re-attempts on the fallback
    lane."""
    root = _make_drill_root(1)
    logs = tempfile.mkdtemp(prefix="beval-single-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, ":FALLBACK-DRILL:", env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        ev, sw, ceil = _lane_records(logs)
        assert ev and len(sw) == 1, (ev, sw)
        assert all((rec.get("detail") or "").startswith(
            "lane-degradation-evidence: ") for rec in ev), ev
        verdicts = [rec for rec in _read_logs(logs)
                    if rec.get("eval_pass") is True]
        assert verdicts, "the single canary must pass on the fallback lane"
        assert all(rec.get("model") == FALLBACK_DRILL_MODEL for rec in verdicts)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


def test_fallback_real_shape_lane_marks():
    """RM-056 residual fix (d): the failed live-smoke's record shape.

    Two evals on a healthy-fallback drill: eval #1 burns its whole retry
    budget on the primary lane (3 provider-classed deaths), the switch arms on
    the 3rd death, and eval #2 — record 4 of the failed smoke — runs and
    passes on the fallback lane. Asserts every primary death carries the
    evidence mark, exactly one lane-switch mark spans the run, and no record
    after the switch carries the dead lane's name (record 4's two defects).
    """
    root = _make_drill_root(2)
    logs = tempfile.mkdtemp(prefix="beval-realshape-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, ":FALLBACK-DRILL:", env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        recs = _read_logs(logs)
        ev, sw, ceil = _lane_records(logs)
        assert len(sw) == 1 and not ceil, (ev, sw, ceil)

        # (b) every primary-lane model-resolution death carries the evidence
        # mark: the two verdict-less fresh-retry deaths AND the terminal one.
        deaths = [rec for rec in recs
                  if rec.get("model") == DRILL_PRIMARY_MODEL
                  and runner.is_model_resolution_error(rec.get("detail"))]
        assert len(deaths) == 3, deaths
        assert all((rec.get("detail") or "").startswith(
            "lane-degradation-evidence: ") for rec in deaths), deaths

        # (a) the switch record names the primary id, the fallback lane, the
        # per-run scope, and the trigger class (not a bare list of keys).
        det = sw[0]["detail"]
        assert det.startswith("lane-switch: "), det
        assert (f"{DRILL_PRIMARY_MODEL} -> {FALLBACK_DRILL_MODEL}; per-run"
                in det), det
        assert "ProviderModelNotFoundError" in det, det
        assert sw[0]["model"] == FALLBACK_DRILL_MODEL, sw[0]

        # (a) record-4 shape: post-switch verdicts (eval #2's success and
        # eval #1's rescue) carry the true lane model, never the dead lane's.
        idx_sw = recs.index(sw[0])
        post = [rec for rec in recs[idx_sw:] if rec.get("eval_pass") is not None]
        assert post, "post-switch verdicts expected"
        assert all(rec["model"] == FALLBACK_DRILL_MODEL for rec in post), post
        assert all(rec.get("eval_pass") is True for rec in post), post
        assert not any(rec.get("model") == DRILL_PRIMARY_MODEL
                       for rec in recs[idx_sw:]), recs[idx_sw:]
        # zero stray records: exactly the 3 marked deaths + 1 switch + 2 verdicts
        assert len(recs) == 6, recs
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)


# ---------------------------------------------------------------------------
# RM-085 follow-up (2026-12-24): OpenCode v2 `provider.no-route` shape.
#
# Captured from `.scratch/fallback-lane-content/deterministic-fallback/logs/
# eval-streams/modeling-threats__1-20261224T152548Z-turn0-initial.jsonl`:
# the event carries no legacy `error.name`/`data.ref` — only the structured
# `error.type`/`error.message` fields. The signature must name them, and the
# exact `provider.no-route` type is the existing model-resolution class.
# ---------------------------------------------------------------------------

NO_ROUTE_V2_TYPE = "provider.no-route"
NO_ROUTE_V2_MESSAGE = (
    "Model unavailable: opencode-go/deepseek-v4.1-flash-typo")
NO_ROUTE_V2_STREAM = (
    '{"type":"error","timestamp":1798125924106,'
    '"sessionID":"ses_d5757d05cffeJQZSeFrjxWMJSP",'
    '"error":{"type":"provider.no-route",'
    '"message":"Model unavailable: opencode-go/deepseek-v4.1-flash-typo"}}\n'
)


def test_no_route_v2_signature_and_classification():
    """AC1: the structured v2 event parses as one dead error event; the
    signature names `provider.no-route` and its model-unavailable message
    (not the opaque `error`), and both classifiers see model-resolution. The
    legacy UnknownError name/ref/resolved-cause form is unchanged."""
    ctx = runner.build_context(runner.EvalResult(raw=NO_ROUTE_V2_STREAM))
    assert runner._dead_session(ctx) is True
    assert len(ctx["events"]) == 1 and ctx["events"][0]["type"] == "error"
    sig = runner._error_signature(ctx)
    assert NO_ROUTE_V2_TYPE in sig, sig
    assert NO_ROUTE_V2_MESSAGE in sig, sig
    assert sig != "error", sig
    assert runner.is_model_resolution_error(sig) is True, sig
    assert runner.is_provider_classed_error(sig) is True, sig
    # Legacy error.name form retains name / ref / resolved cause.
    legacy = runner.build_context(runner.EvalResult(
        raw=FATAL_STREAM, stderr=PROVIDER_CAUSE_STDERR))
    legacy_sig = runner._error_signature(legacy)
    assert legacy_sig.startswith("UnknownError ref=err_x"), legacy_sig
    assert "ProviderModelNotFoundError" in legacy_sig, legacy_sig
    print("PASS  v2 no-route signature names type+message and is model-resolution")


def test_no_route_v2_death_window_and_trigger():
    """AC2: three v2 no-route dead turns advance the existing death
    accounting through `_note_provider_death` — each marked, the eval key
    recorded, consecutive_deaths 3, the existing ProviderModelNotFoundError
    window class, and the per-eval trigger true at the three-death threshold.
    Two deaths remain below both thresholds."""
    turns = [("turn0", runner.EvalResult(raw=NO_ROUTE_V2_STREAM)),
             ("turn1", runner.EvalResult(raw=NO_ROUTE_V2_STREAM)),
             ("turn2", runner.EvalResult(raw=NO_ROUTE_V2_STREAM))]
    state = {"active": False, "eval_deaths": 3, "degraded_evals": set(),
             "window_classes": set()}
    assert runner._per_eval_provider_trigger(turns, state) is True
    for _label, res in turns:
        sig = runner._error_signature(runner.build_context(res))
        assert runner._note_provider_death(state, "alpha#1", sig) is True
    assert state["degraded_evals"] == {"alpha#1"}, state
    assert state["consecutive_deaths"] == 3, state
    assert state["window_classes"] == {"ProviderModelNotFoundError"}, state
    # Two deaths stay below both the T1 counter threshold and the trigger.
    two = turns[:2]
    state2 = {"active": False, "eval_deaths": 3, "degraded_evals": set(),
              "window_classes": set()}
    assert runner._per_eval_provider_trigger(two, state2) is False
    for _label, res in two:
        sig = runner._error_signature(runner.build_context(res))
        assert runner._note_provider_death(state2, "alpha#1", sig) is True
    assert state2["consecutive_deaths"] == 2, state2
    assert runner._per_eval_provider_trigger(two, state2) is False
    print("PASS  v2 no-route deaths advance the existing window and trigger")


def test_no_route_drill_switches_and_reattempts():
    """AC3: the hermetic v2 no-route drill emits the captured error stream
    for the initial attempt plus two fresh retries, switches once on the
    ProviderModelNotFoundError class, and re-attempts to a final PASS on the
    fallback lane with no ceiling record."""
    root = _make_drill_root(1)
    logs = tempfile.mkdtemp(prefix="beval-noroute-logs-")
    env = _fallback_env(BEVAL_FALLBACK_ENABLED="1",
                        DEEPSEEK_API_KEY="sk-test")
    try:
        r = _run_drill(root, logs, ":NO-ROUTE-DRILL:", env)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        recs = _read_logs(logs)
        ev, sw, ceil = _lane_records(logs)
        assert len(sw) == 1 and not ceil, (ev, sw, ceil)
        idx = recs.index(sw[0])
        primary = [rec for rec in recs[:idx]
                   if rec.get("model") == DRILL_PRIMARY_MODEL]
        assert len(primary) == 3, primary
        marked = [rec for rec in primary
                  if (rec.get("detail") or "").startswith(
                      "lane-degradation-evidence: ")]
        assert len(marked) == 3, primary
        assert all(NO_ROUTE_V2_TYPE in (rec.get("detail") or "")
                   for rec in marked), marked
        det = sw[0]["detail"]
        assert det.startswith("lane-switch: "), det
        assert (f"{DRILL_PRIMARY_MODEL} -> {FALLBACK_DRILL_MODEL}; per-run"
                in det), det
        assert "ProviderModelNotFoundError" in det, det
        verdicts = [rec for rec in recs[idx:]
                    if rec.get("eval_pass") is not None]
        assert verdicts, "the bounded re-attempt must produce a final verdict"
        assert verdicts[-1].get("eval_pass") is True, verdicts
        assert verdicts[-1]["model"] == FALLBACK_DRILL_MODEL, verdicts
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  :NO-ROUTE-DRILL: switches on v2 no-route and re-attempts")


def test_no_route_negative_classes_stay_intact():
    """AC4: a different `error.type` with the same `Model unavailable`
    message is not promoted to model-resolution, and agent text merely
    quoting `provider.no-route` remains a content failure with no
    degradation mark or lane switch."""
    # Different structured type, same model-unavailable message text.
    for other_type in ("provider.other", "provider.no-route-extra"):
        stream = (
            '{"type":"error","timestamp":1,"sessionID":"ses_other",'
            f'"error":{{"type":"{other_type}",'
            f'"message":"{NO_ROUTE_V2_MESSAGE}"}}}}\n'
        )
        ctx = runner.build_context(runner.EvalResult(raw=stream))
        assert runner._dead_session(ctx) is True
        sig = runner._error_signature(ctx)
        assert other_type in sig, sig
        assert runner.is_model_resolution_error(sig) is False, sig
        assert runner.is_provider_classed_error(sig) is False, sig
    # Agent text quoting the v2 type is a content failure, never lane evidence.
    e = {"skill": "alpha", "eval_id": 1, "prompt": "p",
         "expect": {"text": ["drill ok"]}, "model_tier": "go"}
    quoted = (
        '{"type":"text","part":{"type":"text",'
        '"text":"the error name is provider.no-route but the answer misses"}}\n'
    )
    d = tempfile.mkdtemp(prefix="beval-noroute-quoted-")
    lane = {"active": False, "eval_deaths": 3, "degraded_evals": set(),
            "window_classes": set(), "consecutive_deaths": 0}
    saved = {k: os.environ.get(k) for k in (
        "BEVAL_MAX_FRESH_RETRIES", "BEVAL_MAX_CONTINUATIONS")}
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "0"
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "0"
    try:
        passed, missing, _path = runner.run_eval(
            e, lambda _e, turn=None: runner.EvalResult(raw=quoted),
            logs_dir=d, model=DRILL_PRIMARY_MODEL, lane_state=lane,
            sleep=lambda _s: None)
        assert not passed and missing
        recs = _read_logs(d)
        assert recs and recs[-1]["outcome"] == "failure", recs
        assert not [rec for rec in recs
                    if (rec.get("detail") or "").startswith(
                        "lane-degradation-evidence: ")], recs
        assert lane["active"] is False and lane["consecutive_deaths"] == 0, lane
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(d, ignore_errors=True)
    print("PASS  other types and quoted prose stay content/negative classes")


# ---------------------------------------------------------------------------
# Weekly-shape recovery (plan weekly-eval-recovery, 2026-12-18).
#
# The real 2026-12-14 weekly shards have four or six selected evals and a
# single stalled eval: one eval produced three first-line stall deaths while
# healthy siblings passed. The pre-existing per-eval trigger was gated to
# `len(selected) == 1`, so these shapes never switched. These tests pin the
# mixed-shard trigger, its negative classes, and timeout evidence retention.
# ---------------------------------------------------------------------------

WEEKLY_FOUR_SKILLS = (
    "auditing-supply-chain",
    "handling-security-incidents",
    "modeling-threats",
    "releasing-a-version",
)
WEEKLY_SIX_SKILLS = (
    "deploying-to-azure-swa",
    "deploying-with-supabase",
    "designing-architecture",
    "designing-cicd",
    "reviewing-code",
    "securing-ci",
)

_MIXED_ENV_DEFAULTS = {
    "DEEPSEEK_API_KEY": "sk-test",
    "BEVAL_FALLBACK_ENABLED": "1",
    "BEVAL_FALLBACK_DEATHS": "3",
    "BEVAL_FALLBACK_EVAL_DEATHS": "3",
    "BEVAL_FALLBACK_MIN_ATTEMPTED": "6",
    "BEVAL_FALLBACK_INFRA_SHARE": "50",
    "BEVAL_FALLBACK_MAX_RERUNS": "1",
    "BEVAL_FALLBACK_RUN_CEILING_USD": "3.00",
    "BEVAL_MAX_CONTINUATIONS": "0",
    "BEVAL_MAX_FRESH_RETRIES": "2",
    "BEVAL_SKIP_PREFLIGHT": "1",
}


def _make_mixed_shard_root(skills):
    """One default-marked eval per named skill (the weekly shard shape)."""
    root = tempfile.mkdtemp(prefix="beval-weekly-shape-")
    for name in skills:
        d = os.path.join(root, name, "evals")
        os.makedirs(d)
        with open(os.path.join(d, "evals.json"), "w", encoding="utf-8") as fh:
            json.dump({"evals": [
                {"id": 1, "prompt": "p", "default": True,
                 "expect": {"text": ["shape ok"]}},
            ]}, fh)
    return root


def _run_mixed_shard(skills, stalled_skill, stalled_factory):
    """Run main() in-process with a mixed stub: exactly one eval follows
    `stalled_factory`, healthy siblings pass their typed assertion."""
    root = _make_mixed_shard_root(skills)
    logs = tempfile.mkdtemp(prefix="beval-weekly-logs-")
    saved = {}
    for key in list(_MIXED_ENV_DEFAULTS) + ["CI", "AI_FRAMEWORK_FREE_TIER"]:
        saved[key] = os.environ.get(key)
        if key in ("CI", "AI_FRAMEWORK_FREE_TIER"):
            os.environ.pop(key, None)
        else:
            os.environ[key] = _MIXED_ENV_DEFAULTS[key]
    stalled_key = f"{stalled_skill}#1"
    original_stub = runner.stub_result

    def mixed_stub(e, mode, calls, lane_state=None):
        if runner.eval_key(e) == stalled_key:
            return stalled_factory(e, lane_state)
        return runner._stub_typed_result(e)

    runner.stub_result = mixed_stub
    original_run_eval = runner.run_eval

    def fast_run_eval(*args, **kwargs):
        kwargs.setdefault("sleep", lambda _s: None)
        return original_run_eval(*args, **kwargs)

    runner.run_eval = fast_run_eval
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = runner.main([
                "--model", DRILL_PRIMARY_MODEL, "--skills-root", root,
                "--logs-dir", logs, "--stub-output", ":MIXED-SHAPE-DRILL:",
                "--no-quarantine", "--default",
            ])
    finally:
        runner.run_eval = original_run_eval
        runner.stub_result = original_stub
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return rc, logs, root, out.getvalue(), err.getvalue()


def test_stall_one_drill_switches_lane_in_weekly_shapes():
    """AC1 (weekly-eval-recovery): in both the four-eval and six-eval weekly
    selections where exactly one eval produces three first-line stall deaths,
    the runner writes three lane-degradation-evidence records and one
    lane-switch record, runs subsequent evals on the fallback lane,
    re-attempts the degraded eval once there, and records a final content
    verdict for every selected eval."""
    shapes = {
        "four-eval": (WEEKLY_FOUR_SKILLS, "modeling-threats",
                      ("5916ms", "3723ms", "3268ms")),
        "six-eval": (WEEKLY_SIX_SKILLS, "designing-architecture",
                     ("4744ms", "4903ms", "4071ms")),
    }
    for label, (skills, stalled_skill, latencies) in shapes.items():
        counter = {"n": 0}

        def stalled_factory(e, lane_state, _counter=counter,
                            _lat=latencies):
            if lane_state and lane_state.get("active"):
                return runner._drill_fallback_pass(e)
            first = _lat[min(_counter["n"], len(_lat) - 1)]
            _counter["n"] += 1
            return runner._drill_stall_result(first)

        rc, logs, root, out, err = _run_mixed_shard(
            skills, stalled_skill, stalled_factory)
        try:
            recs = _read_logs(logs)
            ev, sw, ceil = _lane_records(logs)
            stalled_key = f"{stalled_skill}#1"
            assert len(sw) == 1 and len(ev) == 3 and not ceil, (
                f"{label}: expected 3 lane-degradation-evidence records and one "
                f"lane-switch for the multi-eval single-stall shape; got "
                f"evidence={len(ev)} switches={len(sw)} ceilings={len(ceil)} "
                f"(multi-eval per-eval trigger gated off?) rc={rc}")
            assert all(rec.get("eval") == stalled_key for rec in ev), ev
            assert all("stall (first line " in (rec.get("detail") or "")
                       for rec in ev), ev
            sw_rec = sw[0]
            assert sw_rec["model"] == FALLBACK_DRILL_MODEL, sw_rec
            det = sw_rec.get("detail") or ""
            assert det.startswith(
                f"lane-switch: {DRILL_PRIMARY_MODEL} -> "
                f"{FALLBACK_DRILL_MODEL};"), det
            assert "lane stall" in det, det
            idx_sw = recs.index(sw_rec)
            post = recs[idx_sw + 1:]
            # No post-switch record carries the dead primary lane.
            assert not any(rec.get("model") == DRILL_PRIMARY_MODEL
                           for rec in post), post
            # Every healthy eval after the stalled one runs on the fallback
            # lane (evals before it already passed on the primary lane).
            after_keys = {f"{s}#1" for s in
                          skills[skills.index(stalled_skill) + 1:]}
            subsequent = [rec for rec in post
                          if rec.get("eval") in after_keys
                          and rec.get("eval_pass") is not None]
            assert {rec["eval"] for rec in subsequent} == after_keys, subsequent
            assert all(rec["model"] == FALLBACK_DRILL_MODEL
                       and rec.get("eval_pass") is True
                       for rec in subsequent), subsequent
            prior_keys = {f"{s}#1" for s in
                          skills[:skills.index(stalled_skill)]}
            prior = [rec for rec in recs[:recs.index(ev[0])]
                     if rec.get("eval") in prior_keys
                     and rec.get("eval_pass") is not None]
            assert {rec["eval"] for rec in prior} == prior_keys, prior
            assert all(rec["model"] == DRILL_PRIMARY_MODEL
                       and rec.get("eval_pass") is True
                       for rec in prior), prior
            # The degraded eval is re-attempted exactly once on fallback.
            reattempts = [rec for rec in post if rec.get("eval") == stalled_key
                          and rec.get("eval_pass") is not None]
            assert len(reattempts) == 1, reattempts
            assert reattempts[0]["model"] == FALLBACK_DRILL_MODEL, reattempts[0]
            assert reattempts[0].get("eval_pass") is True, reattempts[0]
            # Every selected eval has a final content verdict (latest True).
            latest = {}
            for rec in recs:
                if rec.get("eval") and rec.get("eval_pass") is not None:
                    latest[rec["eval"]] = rec
            expected = {f"{s}#1" for s in skills}
            assert set(latest) == expected, (set(latest), expected)
            assert all(rec.get("eval_pass") is True
                       for rec in latest.values()), latest
            assert rc == 0, (label, rc, out, err)
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(logs, ignore_errors=True)
    print("PASS  one stalled eval in 4-/6-eval weekly shards switches lane once")


def test_multi_eval_negative_classes_do_not_switch():
    """AC2 (weekly-eval-recovery): in a multi-eval shard a no-first-line
    stall, an external-directory auto-reject, a content failure, and a
    healthy primary-lane run never write lane evidence or switch lanes."""
    stalled_skill = "modeling-threats"
    cases = [
        ("no-first-line stall",
         lambda e, lane_state: runner._drill_stall_result("none"), 1),
        ("external-directory auto-reject",
         lambda e, lane_state: runner.EvalResult(
             raw=runner._DRILL_DEAD_STREAM,
             stderr=runner._DRILL_EXTERNAL_STDERR), 1),
        ("content failure",
         lambda e, lane_state: runner.EvalResult(
             raw='{"type":"text","part":{"type":"text",'
                 '"text":"wrong answer"}}\n'), 1),
        ("healthy primary lane",
         lambda e, lane_state: runner._stub_typed_result(e), 0),
    ]
    for label, factory, want_rc in cases:
        rc, logs, root, out, err = _run_mixed_shard(
            WEEKLY_FOUR_SKILLS, stalled_skill, factory)
        try:
            recs = _read_logs(logs)
            ev, sw, ceil = _lane_records(logs)
            assert not ev and not sw and not ceil, (
                f"{label}: multi-eval run must not mark lane degradation or "
                f"switch; evidence={ev} switches={sw} ceilings={ceil}")
            assert not any(rec.get("model") == FALLBACK_DRILL_MODEL
                           for rec in recs), (label, recs)
            assert rc == want_rc, (label, rc, want_rc, out, err)
            if label == "healthy primary lane":
                verdicts = [rec for rec in recs
                            if rec.get("eval") and rec.get("eval_pass") is not None]
                assert len(verdicts) == len(WEEKLY_FOUR_SKILLS), verdicts
                assert all(rec.get("eval_pass") is True for rec in verdicts), verdicts
        finally:
            shutil.rmtree(root, ignore_errors=True)
            shutil.rmtree(logs, ignore_errors=True)
    print("PASS  multi-eval negative classes never switch lanes")


def test_timeout_partial_stdout_is_preserved():
    """AC3 (weekly-eval-recovery): when `_capture_process` returns partial
    stdout and stderr with `timed_out=True`, the persisted failure artifacts
    retain the synthetic stall stream unchanged and a bounded, redacted
    `-stderr.log` carrying both the server stderr and a clearly marked
    partial-stdout section."""
    secret = "sk-timeout-secret-123"
    marker = "--- partial stdout (timeout; bounded) ---"
    partial_stdout = (
        '{"type":"step_start","timestamp":1,"sessionID":"ses_timeout"}\n'
        '{"type":"text","timestamp":2,"sessionID":"ses_timeout",'
        '"part":{"type":"text","text":"partial-before-hang"}}\n'
        + ("x" * 6000) + "\n")
    server_stderr = ("ERROR server boom key=" + secret + "\n" + ("s" * 6000))
    e = {"skill": "alpha", "eval_id": 1, "prompt": "p", "files": [],
         "timeout": 1, "expect": {"text": ["shape ok"]}, "model_tier": "go"}
    d = tempfile.mkdtemp(prefix="beval-timeout-partial-")
    saved = {k: os.environ.get(k) for k in (
        "DEEPSEEK_API_KEY", "BEVAL_MAX_FRESH_RETRIES",
        "BEVAL_MAX_CONTINUATIONS")}
    os.environ["DEEPSEEK_API_KEY"] = secret
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "0"
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "0"
    original_stage = runner.stage_eval_config
    original_check = runner.sandbox_check
    original_argv = runner.sandbox_argv
    original_capture = runner._capture_process
    runner.stage_eval_config = lambda workdir, environ=None: {
        "xdg_root": os.path.join(workdir, ".opencode-v2", "config"),
        "config_dir": os.path.join(workdir, ".opencode-v2", "config",
                                   "opencode"),
        "config": {}, "skills_dir": os.path.join(workdir, "skills"),
        "grants": [workdir]}
    runner.sandbox_check = lambda *a, **k: None
    runner.sandbox_argv = lambda argv, *a, **k: argv
    runner._capture_process = lambda *a, **k: (
        -9, partial_stdout, server_stderr, True, 4000)
    try:
        result = runner.invoke_opencode(
            e, model="opencode-go/deepseek-v4.1-flash")
        expected_raw = (
            "eval stall: subprocess timed out after 1s with no completion "
            "(first stdout line: 4000ms; transient; subprocess group killed)")
        assert result.raw == expected_raw, result.raw
        assert result.first_event_ms == 4000, result.first_event_ms
        assert marker in result.stderr, (
            "timeout diagnostics dropped the marked partial-stdout section: "
            + repr(result.stderr[:240]))
        assert "partial-before-hang" in result.stderr, result.stderr[:240]
        assert "ERROR server boom" in result.stderr, result.stderr[:240]
        assert secret not in result.stderr, result.stderr
        assert len(result.stderr) <= 4096, len(result.stderr)
        ctx = runner.build_context(result)
        assert runner._error_signature(ctx) == "stall (first line 4000ms)"
        assert runner.is_provider_classed_error(
            runner._error_signature(ctx)) is True

        logs = os.path.join(d, "logs")
        os.makedirs(logs)
        runner.run_eval(
            e, lambda _e, turn=None: result, logs_dir=logs,
            model="opencode-go/deepseek-v4.1-flash", max_retries=0,
            sleep=lambda _s: None)
        sd = os.path.join(logs, "eval-streams")
        stream_files = [f for f in os.listdir(sd) if f.endswith(".jsonl")]
        stderr_files = [f for f in os.listdir(sd) if f.endswith("-stderr.log")]
        assert len(stream_files) == 1, os.listdir(sd)
        assert len(stderr_files) == 1, os.listdir(sd)
        with open(os.path.join(sd, stream_files[0]), encoding="utf-8") as fh:
            stream_body = fh.read()
        assert stream_body == expected_raw, stream_body
        with open(os.path.join(sd, stderr_files[0]), encoding="utf-8") as fh:
            stderr_body = fh.read()
        assert marker in stderr_body, stderr_body[:240]
        assert "partial-before-hang" in stderr_body, stderr_body[:240]
        assert "ERROR server boom" in stderr_body, stderr_body[:240]
        assert secret not in stderr_body, stderr_body
        assert len(stderr_body) <= 4096, len(stderr_body)
    finally:
        runner.stage_eval_config = original_stage
        runner.sandbox_check = original_check
        runner.sandbox_argv = original_argv
        runner._capture_process = original_capture
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(d, ignore_errors=True)
    print("PASS  timeout retains bounded redacted partial stdout evidence")


# ---------------------------------------------------------------------------
# RM-078 / RM-016 / RM-079: fixture roots, sanitized staging, quota+resume.
# ---------------------------------------------------------------------------

STAGE_C_QUOTA_STREAM = json.dumps({
    "type": "error",
    "timestamp": 1795892660640,
    "sessionID": "ses_stage_c",
    "error": {"type": "provider.go-limit", "status": 429,
              "retryAfterMs": 5344000},
}) + "\n"


def test_augment_prompt_single_file_targets_parent_directory():
    """RM-078 AC1: a one-file fixture names its PARENT directory as the root."""
    with tempfile.TemporaryDirectory() as root:
        skills_root = os.path.join(root, "skills")
        fixture = os.path.join(skills_root, "designing-cicd", "evals",
                               "fixtures", "phasewave", "cicd-migrate")
        os.makedirs(fixture)
        open(os.path.join(fixture, "AGENTS.md"), "w", encoding="utf-8").close()
        files = ["fixtures/phasewave/cicd-migrate/AGENTS.md"]
        rels = runner._fixture_repo_rels("designing-cicd", files,
                                         skills_root=skills_root)
        assert rels == ["skills/designing-cicd/evals/fixtures/phasewave/"
                        "cicd-migrate/AGENTS.md"], rels
        # The legacy computation named the FILE (not a directory).
        legacy = os.path.commonpath(rels)
        assert legacy == rels[0] and not os.path.isdir(
            os.path.join(root, legacy))
        out = runner.augment_prompt("write the plan", "/tmp/beval-x", files,
                                    skill="designing-cicd",
                                    skills_root=skills_root)
        expected = os.path.join("skills", "designing-cicd", "evals",
                                "fixtures", "phasewave", "cicd-migrate")
        assert f"/tmp/beval-x/{expected}." in out, out
        appended = out.split("Target repo root (absolute): ", 1)[1]
        assert "AGENTS.md" not in appended.split(".", 1)[0], out
    print("PASS  single-file fixture root is the parent directory, not the file")


def test_single_file_root_typed_assertions_unchanged():
    """RM-078 AC1: designing-cicd#2's typed `expect` still passes/fails as before.

    The root fix may not weaken the typed assertions: a matching artifact+text
    context passes and an absent artifact still fails.
    """
    evals = runner.load_skill_evals(runner.SKILLS_ROOT)
    e = next(x for x in evals
             if x["skill"] == "designing-cicd" and str(x["eval_id"]) == "2")
    assert isinstance(e.get("expect"), dict) and e["expect"], e
    d = tempfile.mkdtemp(prefix="beval-cicd2-")
    try:
        plan = os.path.join(d, ".opencode", "plans", "cicd-topology.md")
        os.makedirs(os.path.dirname(plan))
        with open(plan, "w", encoding="utf-8") as fh:
            fh.write("# CI/CD topology plan\n")
        stream = json.dumps({"type": "text", "part": {
            "type": "text", "text": "see validating-against-official-docs"}}) + "\n"
        ctx = runner.build_context(runner.EvalResult(raw=stream, workdir=d))
        assert runner.assert_eval(e, ctx) == [], runner.assert_eval(e, ctx)
        os.remove(plan)
        ctx2 = runner.build_context(runner.EvalResult(raw=stream, workdir=d))
        assert runner.assert_eval(e, ctx2), "absent artifact must still fail"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("PASS  single-file fixture root leaves designing-cicd#2 assertions intact")


def test_fixture_root_policy_preserves_every_multi_file_eval():
    """RM-078 AC1: the repository audit — 15 single-file/zero multi-file changes."""
    evals = runner.load_skill_evals(runner.SKILLS_ROOT)
    singles, changed = [], []
    for e in evals:
        rels = runner._fixture_repo_rels(e["skill"], e.get("files"),
                                         runner.SKILLS_ROOT)
        if not rels:
            continue
        new = os.path.commonpath([os.path.dirname(r) for r in rels])
        old = os.path.commonpath(rels)
        if len(rels) == 1:
            singles.append(runner.eval_key(e))
            assert new == os.path.dirname(rels[0]), (rels, new)
        elif old != new:
            changed.append((runner.eval_key(e), old, new))
    assert len(singles) == 15, singles
    assert "designing-cicd#2" in singles, singles
    assert changed == [], changed
    print("PASS  fixture-root audit: 15 single-file evals, 0 multi-file changes")


def _make_ambient_config(xdg_root):
    """A synthetic ambient `<XDG>/opencode` with skills, agents, plugins, docs."""
    ambient = os.path.join(xdg_root, "opencode")
    os.makedirs(os.path.join(ambient, "agents"))
    with open(os.path.join(ambient, "agents", "architect.md"), "w",
              encoding="utf-8") as fh:
        fh.write("---\nname: architect\n---\n")
    plugin = os.path.join(ambient, "plugins", "sentinel")
    os.makedirs(plugin)
    with open(os.path.join(plugin, "index.js"), "w", encoding="utf-8") as fh:
        fh.write("export default () => ({});\n")
    os.makedirs(os.path.join(ambient, "reference"))
    with open(os.path.join(ambient, "reference", "model-routing.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# routing\n")

    skill = os.path.join(ambient, "skills", "sourcing-external-skills")
    for sub in ("evals", "references", "scripts", "assets", "node_modules",
                "__pycache__", ".scratch"):
        os.makedirs(os.path.join(skill, sub))
    with open(os.path.join(skill, "SKILL.md"), "w", encoding="utf-8") as fh:
        fh.write("---\nname: sourcing-external-skills\n---\n")
    with open(os.path.join(skill, "evals", "evals.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"evals": [{"id": 1, "prompt": "ANSWER KEY"}]}, fh)
    with open(os.path.join(skill, "references", "format.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# format\n")
    with open(os.path.join(skill, "scripts", "run.py"), "w",
              encoding="utf-8") as fh:
        fh.write("print('hi')\n")
    with open(os.path.join(skill, "assets", "note.txt"), "w",
              encoding="utf-8") as fh:
        fh.write("asset\n")
    with open(os.path.join(skill, "package.json"), "w", encoding="utf-8") as fh:
        fh.write('{"name": "sourcing-external-skills"}')
    for leftover in ("node_modules/x.js", "__pycache__/x.pyc", ".scratch/x"):
        with open(os.path.join(skill, leftover), "w", encoding="utf-8") as fh:
            fh.write("x\n")

    sibling = os.path.join(ambient, "skills", "designing-architecture")
    os.makedirs(os.path.join(sibling, "references"))
    with open(os.path.join(sibling, "SKILL.md"), "w", encoding="utf-8") as fh:
        fh.write("see ../designing-architecture/references/plan-format.md\n")
    with open(os.path.join(sibling, "references", "plan-format.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# plan format\n")

    with open(os.path.join(ambient, "opencode.jsonc"), "w",
              encoding="utf-8") as fh:
        json.dump({
            "agents": {"persona": {"model": "opencode-go/deepseek-v4.1-flash"}},
            "plugins": ["./plugins/"],
            "theme": "dark",
            "permissions": [{"action": "external_directory",
                             "resource": "*", "effect": "allow"}],
        }, fh)
    return ambient


def _decide_permission(rules, path):
    """Last-match external_directory decision (the V2 rule contract)."""
    result = "allow"
    for rule in rules:
        if rule.get("action") != "external_directory":
            continue
        if fnmatch.fnmatch(path, rule.get("resource") or ""):
            result = rule.get("effect", result)
    return result


def test_eval_config_stages_sanitized_skill_corpus():
    """RM-016 AC2: a per-run XDG root with real, sanitized copies of every skill."""
    with tempfile.TemporaryDirectory() as root:
        xdg = os.path.join(root, "ambient")
        ambient = _make_ambient_config(xdg)
        work = os.path.join(root, "beval-work")
        os.makedirs(work)
        staged = runner.stage_eval_config(work, {"XDG_CONFIG_HOME": xdg})
        skills_dir = staged["skills_dir"]
        assert os.path.isdir(skills_dir)
        assert not os.path.islink(skills_dir)
        source_skill = os.path.join(skills_dir, "sourcing-external-skills")
        assert not os.path.islink(source_skill), "staged skill must be a real copy"
        for rel in ("SKILL.md", "references/format.md", "scripts/run.py",
                    "assets/note.txt", "package.json"):
            assert os.path.isfile(os.path.join(source_skill, rel)), rel
        assert os.path.isfile(os.path.join(
            skills_dir, "designing-architecture", "references",
            "plan-format.md")), "sibling reference target must be staged"
        for excluded in ("evals", "node_modules", "__pycache__", ".scratch"):
            assert not os.path.exists(os.path.join(source_skill, excluded)), \
                f"{excluded} leaked into the staged corpus"
        assert os.path.realpath(staged["xdg_root"]) != os.path.realpath(ambient)
        assert os.path.isfile(os.path.join(staged["config_dir"],
                                           "opencode.jsonc"))
    print("PASS  staging: real sanitized skill copies, answer keys excluded")


def test_eval_config_denies_host_answer_key_but_copies_cited_fixtures():
    """RM-016 AC3: host evals/evals.json is denied; cited fixtures still copy."""
    with tempfile.TemporaryDirectory() as root:
        xdg = os.path.join(root, "ambient")
        ambient = _make_ambient_config(xdg)
        work = os.path.join(root, "beval-work")
        os.makedirs(work)
        staged = runner.stage_eval_config(work, {"XDG_CONFIG_HOME": xdg})
        rules = staged["config"]["permissions"]
        host_key = os.path.join(ambient, "skills", "sourcing-external-skills",
                                "evals", "evals.json")
        assert _decide_permission(rules, host_key) == "deny", rules
        staged_key = os.path.join(staged["skills_dir"],
                                  "sourcing-external-skills", "evals",
                                  "evals.json")
        assert not os.path.exists(staged_key), "staged corpus kept an answer key"

        # Per-eval fixture materialization is unchanged, including cited files
        # below a source evals/ directory.
        repo = os.path.join(root, "repo")
        fixture = os.path.join(repo, "skills", "demo", "evals", "fixtures", "a")
        os.makedirs(fixture)
        with open(os.path.join(fixture, "cited.md"), "w", encoding="utf-8") as fh:
            fh.write("cited\n")
        dest = tempfile.mkdtemp(prefix="beval-cited-")
        try:
            copied = runner._copy_fixture_files(
                dest, "demo", ["fixtures/a/cited.md"],
                skills_root=os.path.join(repo, "skills"))
            assert copied == 1, copied
            assert os.path.isfile(os.path.join(
                dest, "skills", "demo", "evals", "fixtures", "a", "cited.md"))
        finally:
            shutil.rmtree(dest, ignore_errors=True)
    print("PASS  host answer key denied; cited fixtures still materialize")


def test_eval_config_preserves_agents_plugins_and_rewrites_permissions():
    """RM-016 AC3: config values survive; permissions are rebuilt deny-first."""
    with tempfile.TemporaryDirectory() as root:
        xdg = os.path.join(root, "ambient")
        ambient = _make_ambient_config(xdg)
        work = os.path.join(root, "beval-work")
        os.makedirs(work)
        staged = runner.stage_eval_config(work, {"XDG_CONFIG_HOME": xdg})
        config = staged["config"]
        assert config["agents"] == {
            "persona": {"model": "opencode-go/deepseek-v4.1-flash"}}, config
        assert config["plugins"] == ["./plugins/"], config
        assert config["theme"] == "dark", config
        rules = config["permissions"]
        assert rules[0] == {"action": "external_directory", "resource": "*",
                            "effect": "deny"}, rules
        assert _decide_permission(rules, os.path.join(work, "artifact.md")) == \
            "allow", rules
        assert _decide_permission(
            rules, os.path.join(ambient, "skills", "x", "evals", "evals.json")) \
            == "deny", rules
        assert _decide_permission(
            rules, os.path.join(ambient, "opencode.jsonc")) == "deny", rules
        assert os.path.isfile(os.path.join(staged["config_dir"], "agents",
                                           "architect.md"))
        assert os.path.isfile(os.path.join(staged["config_dir"], "plugins",
                                           "sentinel", "index.js"))
    print("PASS  agents/plugins/config preserved; permissions rebuilt deny-first")


def test_eval_config_invalid_source_never_launches_opencode():
    """RM-016 AC3: a malformed ambient config fails closed before any spawn."""
    with tempfile.TemporaryDirectory() as root:
        xdg = os.path.join(root, "ambient")
        ambient = _make_ambient_config(xdg)
        with open(os.path.join(ambient, "opencode.jsonc"), "w",
                  encoding="utf-8") as fh:
            fh.write("{ not valid json")
        work = os.path.join(root, "beval-work")
        os.makedirs(work)
        raised = False
        try:
            runner.stage_eval_config(work, {"XDG_CONFIG_HOME": xdg})
        except runner.EvalConfigError:
            raised = True
        assert raised, "stage_eval_config must raise EvalConfigError"

        calls = []
        original = runner._capture_process

        def boom(*_a, **_k):
            calls.append(True)
            raise AssertionError("opencode must not be launched")

        runner._capture_process = boom
        old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = xdg
        try:
            result = runner.invoke_opencode(
                {"skill": "demo", "eval_id": 1, "prompt": "p", "files": []})
        finally:
            runner._capture_process = original
            if old_xdg is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = old_xdg
        assert not calls, calls
        assert "config" in result.raw.lower(), result.raw
    print("PASS  invalid ambient config fails closed before opencode launch")


def test_persist_all_streams_covers_success_and_failure():
    """RM-016 AC4: BEVAL_PERSIST_ALL_STREAMS=1 persists green and red turns."""
    good = ({"skill": "alpha", "eval_id": 1, "expect": {"text": ["A"]},
             "model_tier": "go"},
            '{"type":"text","part":{"type":"text","text":"A"}}\n')
    bad = ({"skill": "alpha", "eval_id": 2, "expect": {"text": ["Z"]},
            "model_tier": "go"}, good[1])
    old = os.environ.get("BEVAL_PERSIST_ALL_STREAMS")
    os.environ["BEVAL_PERSIST_ALL_STREAMS"] = "1"
    d_pass = tempfile.mkdtemp(prefix="beval-all-pass-")
    d_fail = tempfile.mkdtemp(prefix="beval-all-fail-")
    try:
        passed, _missing, _p = runner.run_eval(
            good[0], lambda _e, turn=None: runner.EvalResult(raw=good[1]),
            logs_dir=d_pass)
        assert passed
        stream_files = os.listdir(os.path.join(d_pass, "eval-streams"))
        assert any(f.startswith("alpha__1-") and f.endswith(".jsonl")
                   for f in stream_files), stream_files
        failed, _missing2, _p2 = runner.run_eval(
            bad[0], lambda _e, turn=None: runner.EvalResult(raw=bad[1]),
            logs_dir=d_fail, sleep=lambda _s: None)
        assert not failed
        assert os.listdir(os.path.join(d_fail, "eval-streams"))
    finally:
        if old is None:
            os.environ.pop("BEVAL_PERSIST_ALL_STREAMS", None)
        else:
            os.environ["BEVAL_PERSIST_ALL_STREAMS"] = old
        shutil.rmtree(d_pass, ignore_errors=True)
        shutil.rmtree(d_fail, ignore_errors=True)
    # Default (flag unset) keeps failure-only retention: a green run writes none.
    d_default = tempfile.mkdtemp(prefix="beval-all-default-")
    try:
        runner.run_eval(good[0],
                        lambda _e, turn=None: runner.EvalResult(raw=good[1]),
                        logs_dir=d_default)
        assert not os.path.exists(os.path.join(d_default, "eval-streams")), \
            "green runs must stay stream-free by default"
    finally:
        shutil.rmtree(d_default, ignore_errors=True)
    print("PASS  persist-all-streams: green+red turns persisted on opt-in only")


def test_provider_quota_detector_stage_c_shape_and_reset():
    """RM-079 AC5: the Stage C structured shape and reset resolution."""
    ctx = runner.build_context(runner.EvalResult(raw=STAGE_C_QUOTA_STREAM))
    signal = runner.detect_provider_quota(ctx)
    assert signal, signal
    assert signal["type"] == "provider.go-limit", signal
    assert signal["status"] == 429, signal
    assert signal["retry_after_ms"] == 5344000, signal
    assert signal["observed_at_epoch_ms"] == 1795892660640, signal
    assert signal["reset_at_epoch_ms"] == 1795898004640, signal
    explicit = json.dumps({
        "type": "error", "timestamp": 1795892660640,
        "error": {"type": "provider.go-limit", "status": 429,
                  "retryAfterMs": 5344000, "resetAtEpochMs": 1795898004999},
    }) + "\n"
    signal2 = runner.detect_provider_quota(
        runner.build_context(runner.EvalResult(raw=explicit)))
    assert signal2["reset_at_epoch_ms"] == 1795898004999, signal2
    print("PASS  quota detector: Stage C shape, explicit reset wins")


def test_provider_quota_detector_stderr_shape():
    """RM-079 AC5: HTTP 429 + retry/reset metadata in stderr is detected."""
    stderr = ('2026-11-28T20:24:20Z level=ERROR message=failed '
              'error="HTTP 429 Too Many Requests; retry-after: 5344; '
              'reset_at=2026-11-28T20:33:24.620Z"')
    ctx = runner.build_context(runner.EvalResult(raw="", stderr=stderr))
    signal = runner.detect_provider_quota(ctx)
    assert signal, signal
    assert signal["status"] == 429, signal
    assert signal["retry_after_ms"] == 5344000, signal
    assert signal["reset_at_epoch_ms"] == 1795898004620, signal
    print("PASS  quota detector: stderr 429 shape with retry/reset metadata")


def test_provider_quota_detector_ignores_quoted_content():
    """RM-079 AC5: quoted text/tool/prose never triggers; other classes stay."""
    quoted = (
        json.dumps({"type": "text", "part": {"type": "text", "text":
                   "provider.go-limit 429 retryAfterMs=5344000 "
                   "reset 2026-11-28T20:33:24.620Z"}}) + "\n" +
        _tool_stream("shell", command="echo provider.go-limit 429")
    )
    assert runner.detect_provider_quota(
        runner.build_context(runner.EvalResult(raw=quoted))) is None
    assert runner.detect_provider_quota(
        runner.build_context(runner.EvalResult(raw=FATAL_STREAM))) is None
    assert runner.detect_provider_quota(
        runner.build_context(runner.EvalResult(
            raw="eval stall: subprocess timed out after 240s"))) is None
    print("PASS  quota detector ignores quoted prose; other classes unchanged")


def test_quota_attempt_stops_before_retries_assertions_and_quarantine():
    """RM-079 AC6: one 429 stops the attempt before any retry/assert/quarantine."""
    e = {"skill": "alpha", "eval_id": 1, "expect": {"text": ["A"]},
         "model_tier": "go"}
    d = tempfile.mkdtemp(prefix="beval-quota-attempt-")
    quarantine_path = os.path.join(d, "quarantine.json")
    lane = {"active": False, "consecutive_deaths": 0, "degraded_evals": set(),
            "window_classes": set()}
    calls = {"n": 0}

    def stub(_e, turn=None):
        calls["n"] += 1
        return runner.EvalResult(raw=STAGE_C_QUOTA_STREAM)

    old_cont = os.environ.get("BEVAL_MAX_CONTINUATIONS")
    old_fresh = os.environ.get("BEVAL_MAX_FRESH_RETRIES")
    os.environ["BEVAL_MAX_CONTINUATIONS"] = "2"
    os.environ["BEVAL_MAX_FRESH_RETRIES"] = "2"
    try:
        quota_out = {}
        passed, missing, _path = runner.run_eval(
            e, stub, logs_dir=d, max_retries=2,
            quarantine_path=quarantine_path, lane_state=lane,
            sleep=lambda _s: None, quota_out=quota_out)
        assert passed is None, passed
        assert calls["n"] == 1, calls
        records = [r for r in _read_logs(d) if r.get("eval") == "alpha#1"]
        assert len(records) == 1, records
        assert records[0]["outcome"] == "error", records[0]
        assert records[0]["eval_pass"] is None, records[0]
        assert (records[0]["detail"] or "").startswith("provider-quota: "), \
            records[0]
        assert os.listdir(os.path.join(d, "eval-streams")), "stream not persisted"
        assert not os.path.exists(quarantine_path), "quota must not quarantine"
        assert lane["consecutive_deaths"] == 0 and lane["degraded_evals"] == set()
        assert lane["active"] is False
        assert quota_out["signal"]["status"] == 429
    finally:
        for key, old in (("BEVAL_MAX_CONTINUATIONS", old_cont),
                         ("BEVAL_MAX_FRESH_RETRIES", old_fresh)):
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        shutil.rmtree(d, ignore_errors=True)
    print("PASS  quota attempt stops before retries/assertions/quarantine")


def _run_resume(root, queue_path, logs, env, stub=None, extra=None):
    args = [sys.executable, RUNNER, "--resume-queue", queue_path,
            "--skills-root", root, "--logs-dir", logs]
    if stub:
        args += ["--stub-output", stub]
    if extra:
        args += list(extra)
    return subprocess.run(args, capture_output=True, text=True, env=env)


def _drill_selection(root):
    return [{"key": runner.eval_key(e),
             "fingerprint": runner.eval_fingerprint(e)}
            for e in runner.load_skill_evals(root)]


def _write_queue(path, root, pending, results, reset_ms,
                 model=DRILL_PRIMARY_MODEL, quota=True):
    now = runner._utc_now_iso()
    queue = {
        "schema_version": 1,
        "created_at": now,
        "updated_at": now,
        "model": model,
        "selection": _drill_selection(root),
        "pending": list(pending),
        "results": dict(results),
        "quota": ({"type": "provider.go-limit", "status": 429,
                   "observed_at_epoch_ms": 1795892660640,
                   "retry_after_ms": 5344000,
                   "reset_at_epoch_ms": reset_ms} if quota else None),
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(queue, fh)
    return queue


def test_quota_suite_stops_and_persists_resume_queue():
    """RM-079 AC7: the run stops at the quota boundary and checkpoints atomically."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-quota-suite-")
    try:
        result = _run_drill(root, logs, ":QUOTA-DRILL:", _fallback_env())
        assert result.returncode == 3, (result.returncode, result.stdout,
                                        result.stderr)
        assert "INFRA" in result.stdout, result.stdout
        keys = [r.get("eval") for r in _read_logs(logs) if r.get("eval")]
        assert keys[:2] == ["drillskill#1", "drillskill#2"], keys
        assert "drillskill#3" not in keys, keys
        queue_path = os.path.join(logs, "provider-quota-resume.json")
        with open(queue_path, encoding="utf-8") as fh:
            queue = json.load(fh)
        assert queue["schema_version"] == 1, queue
        assert [s["key"] for s in queue["selection"]] == [
            "drillskill#1", "drillskill#2", "drillskill#3"], queue
        assert queue["pending"] == ["drillskill#2", "drillskill#3"], queue
        assert queue["results"]["drillskill#1"]["eval_pass"] is True, queue
        assert "drillskill#2" not in queue["results"], queue
        assert queue["quota"]["status"] == 429, queue
        assert queue["quota"]["reset_at_epoch_ms"] == 1795898004640, queue
        _ev, switches, ceilings = _lane_records(logs)
        assert not switches and not ceilings, (switches, ceilings)
        assert not [f for f in os.listdir(logs) if f.endswith(".tmp")], \
            "atomic write left a temp file"
        # No content failure was recorded for the unmeasured cases.
        assert not [r for r in _read_logs(logs)
                    if r.get("eval") in ("drillskill#2", "drillskill#3")
                    and r.get("eval_pass") is False]
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  quota suite stops at case 2 and writes the resume checkpoint")


def test_quota_resume_before_reset_makes_no_content_attempt():
    """RM-079 AC8: before reset, resume exits 3 with no model call or rewrite."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-resume-early-")
    queue_path = os.path.join(logs, "provider-quota-resume.json")
    try:
        _write_queue(queue_path, root, ["drillskill#2", "drillskill#3"],
                     {"drillskill#1": {"eval_pass": True, "outcome": "success",
                                       "model": DRILL_PRIMARY_MODEL,
                                       "run_id": "r1"}},
                     reset_ms=int(time.time() * 1000) + 3600_000)
        before = open(queue_path, encoding="utf-8").read()
        result = _run_resume(root, queue_path, logs, _fallback_env(), stub="ALL")
        assert result.returncode == 3, (result.returncode, result.stdout,
                                        result.stderr)
        assert _read_logs(logs) == [], _read_logs(logs)
        assert open(queue_path, encoding="utf-8").read() == before
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  resume before reset: exit 3, no model call, no rewrite")


def test_quota_resume_rejects_changed_evidence_context():
    """RM-079 AC8: model/logs-dir/fingerprint conflicts exit 2 before any call."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-resume-reject-")
    queue_path = os.path.join(logs, "provider-quota-resume.json")
    reset = int(time.time() * 1000) + 3600_000
    try:
        _write_queue(queue_path, root, ["drillskill#2"], {},
                     reset_ms=reset)
        other_logs = tempfile.mkdtemp(prefix="beval-resume-other-")
        try:
            conflict = _run_resume(root, queue_path, logs, _fallback_env(),
                                   stub="ALL",
                                   extra=["--model", "opencode-go/other"])
            assert conflict.returncode == 2, (conflict.returncode,
                                              conflict.stderr)
        finally:
            shutil.rmtree(other_logs, ignore_errors=True)
        mismatched_dir = tempfile.mkdtemp(prefix="beval-resume-dir-")
        try:
            wrong = _run_resume(root, queue_path, mismatched_dir,
                                _fallback_env(), stub="ALL")
            assert wrong.returncode == 2, (wrong.returncode, wrong.stderr)
        finally:
            shutil.rmtree(mismatched_dir, ignore_errors=True)
        # A changed eval contract cannot merge silently.
        data = json.load(open(queue_path, encoding="utf-8"))
        data["selection"][0]["fingerprint"] = "deadbeef"
        with open(queue_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        changed = _run_resume(root, queue_path, logs, _fallback_env(), stub="ALL")
        assert changed.returncode == 2, (changed.returncode, changed.stderr)
        assert _read_logs(logs) == [], _read_logs(logs)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  resume rejects model/logs-dir/fingerprint changes before a call")


def test_quota_resume_runs_only_pending_cases():
    """RM-079 AC8: after reset, only pending cases run in fresh sessions."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-resume-pending-")
    queue_path = os.path.join(logs, "provider-quota-resume.json")
    try:
        _write_queue(queue_path, root, ["drillskill#2", "drillskill#3"],
                     {"drillskill#1": {"eval_pass": True, "outcome": "success",
                                       "model": DRILL_PRIMARY_MODEL,
                                       "run_id": "r1"}},
                     reset_ms=int(time.time() * 1000) - 1000)
        result = _run_resume(root, queue_path, logs, _fallback_env(), stub="ALL")
        assert result.returncode == 0, (result.returncode, result.stdout,
                                        result.stderr)
        keys = sorted(r["eval"] for r in _read_logs(logs) if r.get("eval"))
        assert keys == ["drillskill#2", "drillskill#3"], keys
        queue = json.load(open(queue_path, encoding="utf-8"))
        assert queue["pending"] == [], queue
        assert set(queue["results"]) == {"drillskill#1", "drillskill#2",
                                         "drillskill#3"}, queue
        assert queue["results"]["drillskill#1"]["eval_pass"] is True, queue
        assert "completed_at" in queue, queue
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  resume runs only the pending cases after reset")


def test_quota_resume_merges_pre_post_without_duplicate_verdicts():
    """RM-079 AC9: one final verdict per key across the combined evidence."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-resume-merge-")
    queue_path = os.path.join(logs, "provider-quota-resume.json")
    try:
        _write_queue(queue_path, root, ["drillskill#2", "drillskill#3"],
                     {"drillskill#1": {"eval_pass": True, "outcome": "success",
                                       "model": DRILL_PRIMARY_MODEL,
                                       "run_id": "r1"}},
                     reset_ms=int(time.time() * 1000) - 1000)
        result = _run_resume(root, queue_path, logs, _fallback_env(), stub="ALL")
        assert result.returncode == 0, (result.returncode, result.stderr)
        counts = {}
        for rec in _read_logs(logs):
            if rec.get("eval") and rec.get("eval_pass") is not None:
                counts[rec["eval"]] = counts.get(rec["eval"], 0) + 1
        assert counts == {"drillskill#2": 1, "drillskill#3": 1}, counts
        queue = json.load(open(queue_path, encoding="utf-8"))
        assert all(v["eval_pass"] is True for v in queue["results"].values())
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  pre/post verdicts merge without duplicates")


def test_quota_resume_preserves_pre_429_content_failure():
    """RM-079 AC9: a pre-429 content failure is kept and never rerun."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-resume-prefail-")
    queue_path = os.path.join(logs, "provider-quota-resume.json")
    try:
        _write_queue(queue_path, root, ["drillskill#2", "drillskill#3"],
                     {"drillskill#1": {"eval_pass": False, "outcome": "failure",
                                       "model": DRILL_PRIMARY_MODEL,
                                       "run_id": "r1"}},
                     reset_ms=int(time.time() * 1000) - 1000)
        result = _run_resume(root, queue_path, logs, _fallback_env(), stub="ALL")
        assert result.returncode == 1, (result.returncode, result.stdout,
                                        result.stderr)
        keys = [r["eval"] for r in _read_logs(logs) if r.get("eval")]
        assert "drillskill#1" not in keys, keys
        queue = json.load(open(queue_path, encoding="utf-8"))
        assert queue["results"]["drillskill#1"]["eval_pass"] is False, queue
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  pre-429 content failure preserved and never rerun")


def test_completed_quota_queue_is_idempotent():
    """RM-079 AC9: repeating resume on a completed queue makes no model call."""
    root = _make_drill_root(3)
    logs = tempfile.mkdtemp(prefix="beval-resume-idem-")
    queue_path = os.path.join(logs, "provider-quota-resume.json")
    try:
        _write_queue(queue_path, root, [],
                     {f"drillskill#{i}": {"eval_pass": True,
                                           "outcome": "success",
                                           "model": DRILL_PRIMARY_MODEL,
                                           "run_id": f"r{i}"}
                      for i in range(1, 4)},
                     reset_ms=int(time.time() * 1000) - 1000)
        before = open(queue_path, encoding="utf-8").read()
        result = _run_resume(root, queue_path, logs, _fallback_env(), stub="ALL")
        assert result.returncode == 0, (result.returncode, result.stderr)
        assert _read_logs(logs) == [], _read_logs(logs)
        assert open(queue_path, encoding="utf-8").read() == before
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(logs, ignore_errors=True)
    print("PASS  completed quota queue is idempotent (no model call)")


def main():
    tests = [
        test_assert_behavior,
        test_run_eval_pass_and_fail,
        test_fresh_retry_on_dead_session,
        test_nudge_applies_to_fresh_session,
        test_all_turns_persisted_on_failure,
        test_phrases_survive_whitespace_wrapping,
        test_cli_pass_branch,
        test_cli_fail_branch,
        test_deferred_excluded,
        test_subset_sharding,
        test_ci_free_only,
        test_model_flag_and_ci_guard,
        test_default_marker_selection_and_fallback,
        test_core_marker_selection,
        test_selected_path_ignores_limit,
        test_cli_list_default_and_core,
        test_repo_core_and_default_markers,
        test_event_stream_parse_and_final_text,
        test_action_predicate,
        test_artifact_predicate,
        test_artifact_hidden_file_discovered,
        test_artifact_v2_path_event,
        test_artifact_legacy_filepath_event_still_works,
        test_text_predicate_and_expect_wins,
        test_parse_failure_fails_closed,
        test_seven_canaries_replay_fixtures,
        test_event_fixture_cli,
        test_typed_stub_synthesis,
        test_dead_session_error_signature_in_log,
        test_opencode_run_args_capture_server_logs,
        test_persist_streams_redacts_stderr_and_writes_it,
        test_last_record_drives_cli_summary_class,
        test_resolved_cause_and_model_resolution_detector,
        test_model_listed_and_preflight_model,
        test_fresh_retry_backoff_uses_injected_sleep,
        test_infra_death_does_not_quarantine_but_content_miss_does,
        test_eval_record_carries_measured_tokens_and_duration,
        test_augment_prompt_gives_absolute_root,
        test_fixture_repo_rels_matches_materialized_layout,
        test_sandbox_env_scrubs_ci_paths,
        test_eval_timeout_override_precedence,
        test_capture_process_measures_first_event_ms,
        test_capture_process_first_event_ms_is_none_on_zero_event_timeout,
        test_capture_process_ignores_stderr_for_first_event,
        test_load_skill_evals_carries_timeout,
        test_has_work_activity_counts_bash_writes,
        test_bash_writes_suppress_the_zero_write_nudge,
        test_legacy_eval_capped_at_one_nudge,
        test_no_event_stall_stops_after_two_attempts,
        test_fixture_copy_contained_layout,
        test_fixture_dotfixture_source_materializes_real_name,
        test_crash_isolation_records_infra_and_continues,
        test_completeness_assertion_names_missing_eval,
        test_eval_record_carries_eval_key,
        test_stall_stderr_persisted,
        test_cli_completeness_uses_default_logs_dir,
        test_tier_conflict_warning_on_model_flag,
        test_artifact_miss_message_split,
        test_zero_selection_quarantine_diagnostics,
        test_emit_flushes_print,
        test_fallback_is_provider_classed_error,
        test_fallback_lane_model_holder,
        test_error_signature_stall_shapes,
        test_stall_class_truth_table,
        test_per_eval_trigger_stall_deaths,
        test_stall_evidence_records_carry_eval_key,
        test_stall_drill_switches_lane,
        test_stall_no_first_line_never_switches,
        test_fallback_drill_switch_and_marking,
        test_fallback_disabled_exits_three,
        test_fallback_enabled_no_key_unavailable,
        test_external_reject_never_switches,
        test_fallback_primary_healthy_records_no_lane,
        test_fallback_ceiling_stops_with_exit_four,
        test_fallback_per_eval_single_canary,
        test_fallback_real_shape_lane_marks,
        test_no_route_v2_signature_and_classification,
        test_no_route_v2_death_window_and_trigger,
        test_no_route_drill_switches_and_reattempts,
        test_no_route_negative_classes_stay_intact,
        test_stall_one_drill_switches_lane_in_weekly_shapes,
        test_multi_eval_negative_classes_do_not_switch,
        test_timeout_partial_stdout_is_preserved,
        test_augment_prompt_single_file_targets_parent_directory,
        test_single_file_root_typed_assertions_unchanged,
        test_fixture_root_policy_preserves_every_multi_file_eval,
        test_eval_config_stages_sanitized_skill_corpus,
        test_eval_config_denies_host_answer_key_but_copies_cited_fixtures,
        test_eval_config_preserves_agents_plugins_and_rewrites_permissions,
        test_eval_config_invalid_source_never_launches_opencode,
        test_persist_all_streams_covers_success_and_failure,
        test_provider_quota_detector_stage_c_shape_and_reset,
        test_provider_quota_detector_stderr_shape,
        test_provider_quota_detector_ignores_quoted_content,
        test_quota_attempt_stops_before_retries_assertions_and_quarantine,
        test_quota_suite_stops_and_persists_resume_queue,
        test_quota_resume_before_reset_makes_no_content_attempt,
        test_quota_resume_rejects_changed_evidence_context,
        test_quota_resume_runs_only_pending_cases,
        test_quota_resume_merges_pre_post_without_duplicate_verdicts,
        test_quota_resume_preserves_pre_429_content_failure,
        test_completed_quota_queue_is_idempotent,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {e}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
