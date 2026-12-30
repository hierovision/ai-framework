#!/usr/bin/env python3
"""RED-first contract tests for scripts/observe_completion.py (RM-058).

Hermetic: a unified stub `opencode` on PATH serves both the dispatch stream
(contract-invalid failure case) and the wake delivery (`--session` case); the
orchestrator session lives in an `OPENCODE_DB_PATH` fixture; the poll loop is
driven with an injectable `sleep` / `now` so no real waiting happens.

Covers AC1 (wake-on-success within SLA), AC2 (failure + abort enumeration),
AC3 (rule-1 quiescence gate), AC4 (deadline escalation is durable), AC7
(heartbeat line ownership / poll-gated claims), AC9 (RM-059 seam intact).

Run: python3 scripts/test_observe_completion.py
"""
import contextlib
import datetime
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
OBSERVE = os.path.join(HERE, "observe_completion.py")
DISPATCH = os.path.join(HERE, "dispatch_agent.py")
RECONCILE = os.path.join(HERE, "reconcile_dispatches.py")


def _ts(offset=0):
    return (datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(seconds=offset)).strftime("%Y-%m-%dT%H:%M:%SZ")

# One stub serves both roles: a wake delivery is identified by `--attach`
# (the amended D2 vehicle); otherwise it emits a canned `--format json`
# dispatch stream.
STUB_OPENCODE = r'''#!/usr/bin/env python3
"""Stub opencode for test_observe_completion.py (no model calls)."""
import json
import os
import sys

argv = sys.argv[1:]

if argv[:1] == ["api"]:
    out = os.environ.get("WAKE_STUB_OUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(argv) + "\n")
    if os.environ.get("WAKE_STUB_FAIL"):
        print('{"_tag": "InternalError"}')
        print("HTTP 500 Internal Server Error")
        sys.exit(0)
    if os.environ.get("WAKE_STUB_404"):
        print('{"_tag": "SessionNotFoundError"}')
        print("HTTP 404 Not Found")
        sys.exit(0)
    method = argv[1] if len(argv) > 1 else ""
    path = argv[2] if len(argv) > 2 else ""
    if method == "GET" and path.startswith("/api/session/"):
        sid = path.rsplit("/", 1)[-1]
        print(json.dumps({"data": {"id": sid}}))
        sys.exit(0)
    print('{"ok": true}')
    sys.exit(0)

mode = os.environ.get("STUB_MODE", "valid")
sid = "ses_stub_valid"


def emit(obj):
    print(json.dumps(obj), flush=True)


emit({"type": "step_start", "sessionID": sid,
      "part": {"type": "step-start", "sessionID": sid}})
if mode == "missmarker":
    text = "Verification: all green"
else:
    text = "Verification: all green\nHandoff: ready"
emit({"type": "text", "sessionID": sid,
      "part": {"type": "text", "sessionID": sid, "text": text}})
emit({"type": "step_finish", "sessionID": sid,
      "part": {"type": "step-finish", "tokens": {"input": 1, "output": 1},
               "cost": 0.0}})
'''


# --- helpers -----------------------------------------------------------------

def _load_observe():
    assert os.path.isfile(OBSERVE), "scripts/observe_completion.py missing (red-first)"
    spec = importlib.util.spec_from_file_location("observe_completion", OBSERVE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stub_bin(td):
    bin_dir = os.path.join(td, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    stub = os.path.join(bin_dir, "opencode")
    with open(stub, "w", encoding="utf-8") as fh:
        fh.write(STUB_OPENCODE)
    os.chmod(stub, 0o755)
    return bin_dir


def _blocks(parts):
    blocks = []
    closed = False
    for d in parts:
        t = d.get("type")
        if t == "text":
            blocks.append({"type": "text", "text": d.get("text") or ""})
        elif t == "tool":
            blocks.append({"type": "tool", "name": d.get("tool"),
                           "state": d.get("state") or {}})
        elif t in ("step-finish", "step_finish"):
            closed = True
    return blocks, closed


def _insert_messages(con, sid, parts, updated):
    blocks, closed = _blocks(parts)
    data = {"content": blocks}
    if closed:
        data["finish"] = "stop"
    con.execute(
        "INSERT INTO session_message (id, session_id, type, seq, "
        "time_created, time_updated, data) VALUES (?,?,?,?,?,?,?)",
        (f"{sid}-m0", sid, "assistant", 1, 1000, updated, json.dumps(data)))


def _make_db(path, sessions):
    """sessions: list of (sid, parts, time_updated) -> V2 storage fixture."""
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, model TEXT, title TEXT, "
        "agent TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
        "time_updated INTEGER, time_created INTEGER, directory TEXT, "
        "parent_id TEXT, time_idle INTEGER, idle_outcome TEXT)")
    con.execute(
        "CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, "
        "seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)")
    for sid, parts, updated in sessions:
        con.execute(
            "INSERT INTO session_v2 (id, model, title, agent, cost, "
            "tokens_input, tokens_output, time_updated, time_created) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, None, "orchestrator", "architect", 0, 0, 0, updated, 1000))
        _insert_messages(con, sid, parts, updated)
    con.commit()
    con.close()


def _set_parts(path, sid, parts, updated):
    con = sqlite3.connect(path)
    con.execute("DELETE FROM session_message WHERE session_id=?", (sid,))
    _insert_messages(con, sid, parts, updated)
    con.execute("UPDATE session_v2 SET time_updated=? WHERE id=?", (updated, sid))
    con.commit()
    con.close()


def _normalized_part_rows(parts):
    """Convert inline test part dicts to 2.4.2 `session_part` data rows."""
    rows, finish = [], None
    for d in parts:
        t = (d.get("type") or "").replace("_", "-")
        if t in ("step-finish", "step_finish"):
            finish = "stop"
        elif t == "tool":
            rows.append({"type": "tool", "name": d.get("tool"),
                         "state": d.get("state") or {}})
        elif t == "text":
            rows.append({"type": "text", "text": d.get("text") or ""})
        elif t == "reasoning":
            rows.append({"type": "reasoning", "text": d.get("text") or ""})
    return rows, finish


def _insert_normalized_message(con, sid, parts, updated):
    rows, finish = _normalized_part_rows(parts)
    data = {"content": []}
    if finish:
        data["finish"] = finish
    con.execute(
        "INSERT INTO session_message (id, session_id, type, seq, "
        "time_created, time_updated, data) VALUES (?,?,?,?,?,?,?)",
        (f"{sid}-m0", sid, "assistant", 1, 1000, updated, json.dumps(data)))
    for ordinal, row in enumerate(rows):
        con.execute(
            "INSERT INTO session_part (message_id, session_id, ordinal, type,"
            " call_id, time_created, time_updated, data)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (f"{sid}-m0", sid, ordinal, row["type"], None, 1000 + ordinal,
             updated, json.dumps(row)))


def _make_normalized_db(path, sessions):
    """Opt-in 2.4.2 fixture: `session_part` rows + `content == []` messages.
    Existing inline `_make_db` fixtures and helpers stay unchanged."""
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, model TEXT, title TEXT, "
        "agent TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
        "time_updated INTEGER, time_created INTEGER, directory TEXT, "
        "parent_id TEXT, time_idle INTEGER, idle_outcome TEXT)")
    con.execute(
        "CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, "
        "seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)")
    con.execute(
        "CREATE TABLE session_part (message_id TEXT, session_id TEXT, "
        "ordinal INTEGER, type TEXT, call_id TEXT, time_created INTEGER, "
        "time_updated INTEGER, data TEXT)")
    for sid, parts, updated in sessions:
        con.execute(
            "INSERT INTO session_v2 (id, model, title, agent, cost, "
            "tokens_input, tokens_output, time_updated, time_created) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, None, "orchestrator", "architect", 0, 0, 0, updated, 1000))
        _insert_normalized_message(con, sid, parts, updated)
    con.commit()
    con.close()


def _set_normalized_parts(path, sid, parts, updated):
    con = sqlite3.connect(path)
    con.execute("DELETE FROM session_message WHERE session_id=?", (sid,))
    con.execute("DELETE FROM session_part WHERE session_id=?", (sid,))
    _insert_normalized_message(con, sid, parts, updated)
    con.execute("UPDATE session_v2 SET time_updated=? WHERE id=?", (updated, sid))
    con.commit()
    con.close()


IDLE = [{"type": "text", "text": "done"}, {"type": "step-finish"}]
IN_FLIGHT = [{"type": "tool", "tool": "bash",
              "state": {"status": "running", "input": {"command": "sleep 999"}}}]
# mid-generation: the newest assistant step is open (trailing step-start), no
# tool in flight -- the 2026-10-15 generation-blindness instance (AC3b).
OPEN_STEP = [{"type": "text", "text": "partial"}, {"type": "step-start"}]


def _write_hb(path, lines):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _hb_lines(path):
    return [l for l in open(path, encoding="utf-8").read().splitlines() if l.strip()]


def _cfg(obs, hb, agent="architect", sid="ses_orch", child="ses_stub_valid",
         result=None, logs=None, wake_url="http://127.0.0.1:4096",
         wake_agent="curator", **extra):
    argv = ["--heartbeat", hb, "--agent", agent,
            "--orchestrator-session", sid,
            "--interval", "0", "--deadline", "300", "--liveness-seconds", "480"]
    if child:
        argv += ["--child-session", child]
    if result:
        argv += ["--result", result]
    if logs:
        argv += ["--logs-dir", logs]
    if wake_agent:
        argv += ["--wake-agent", wake_agent]
    if wake_url:
        argv += ["--wake-url", wake_url]
    for k, v in extra.items():
        argv += ["--" + k.replace("_", "-"), str(v)]
    return obs.build_parser().parse_args(argv)


@contextlib.contextmanager
def _env(overrides):
    old = {}
    for k, v in overrides.items():
        old[k] = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _invs(path):
    if not os.path.isfile(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def _run_dispatch(td, extra, mode="valid"):
    bin_dir = _stub_bin(td)
    prompt = os.path.join(td, "prompt.md")
    with open(prompt, "w", encoding="utf-8") as fh:
        fh.write("Do the thing.")
    out = os.path.join(td, "result.md")
    logs = os.path.join(td, "logs")
    cmd = [sys.executable, DISPATCH, "--agent", "architect",
           "--prompt-file", prompt, "--out", out, "--logs-dir", logs,
           "--timeout", "10"] + list(extra)
    env = dict(os.environ)
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    env["STUB_MODE"] = mode
    subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=REPO,
                   timeout=60)
    return out, logs


# --- AC1: wake-on-success, owner-ping-free -----------------------------------

def test_ac1_wake_on_success_exactly_once():
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac1-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IDLE, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, result=os.path.join(td, "result.md"),
                   logs=os.path.join(td, "logs"),
                   wake_url="http://127.0.0.1:4096", wake_agent="curator")
        shutil.rmtree(os.path.join(td, "logs"), ignore_errors=True)
        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_WAKE_URL": None, "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=lambda s: None)
        assert rc == 0, rc
        invs = _invs(inv)
        assert len(invs) == 3, invs
        # AC1/AC19: preflight -> switch agent -> prompt, all on the same id.
        calls = [(i[1], i[2]) for i in invs]
        assert calls == [
            ("GET", "/api/session/ses_orch"),
            ("POST", "/api/session/ses_orch/agent"),
            ("POST", "/api/session/ses_orch/prompt"),
        ], calls
        assert '"agent": "curator"' in invs[1][-1], invs[1]
        text = invs[2][-1]
        assert "DISPATCH WAKE architect outcome=success" in text, text
        assert "DISPATCH WAKE architect outcome=success" in text, text
        assert "child=ses_stub_valid" in text, text
        assert hb in text, text
        # exactly one WAKE line, and it is the last heartbeat line
        lines = _hb_lines(hb)
        wakes = [l for l in lines if " WAKE " in l]
        assert len(wakes) == 1, lines
        assert lines[-1] == wakes[0], lines
        # the observer wrote its SURVEY proof (child evidence existed)
        assert sum(1 for l in lines if " SURVEY " in l) == 1, lines
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- AC2: failure + abort both enumerated ------------------------------------

def test_api_server_uses_cli_for_local_service_url():
    """A local service URL must use the authenticated `opencode api` CLI.

    Passing the local discovery URL to `api_call` as `server` uses direct HTTP
    without the service password and gets 401, deferring every wake.
    """
    obs = _load_observe()
    with _env({"OPENCODE_V2_SERVICE_URL": "http://127.0.0.1:4096",
               "OPENCODE_V2_API_VIA_CLI": None}):
        assert obs._api_server("http://127.0.0.1:4096") is None
        assert obs._api_server("https://remote.example") == "https://remote.example"
    with _env({"OPENCODE_V2_SERVICE_URL": "http://127.0.0.1:4096",
               "OPENCODE_V2_API_VIA_CLI": "1"}):
        assert obs._api_server("https://remote.example") is None


def test_api_call_never_uses_discovered_url_for_http():
    """2026-12-15 (delegation-wake-hardening): api_call must not take the
    unauthenticated direct-HTTP path for a `service status`-discovered URL;
    with no caller-supplied URL it runs the authenticated `opencode api` CLI."""
    obs = _load_observe()
    v2 = obs.v2
    seen = {"runs": [], "http": []}
    real_run, real_http = v2.subprocess.run, v2._http
    real_cache = dict(v2._service_cache)

    class Proc:
        def __init__(self, out):
            self.stdout = out
            self.stderr = ""
            self.returncode = 0

    def fake_run(argv, **kw):
        seen["runs"].append(list(argv))
        if len(argv) >= 2 and argv[1] == "service":
            return Proc('{"urls": ["http://127.0.0.1:51303"]}')
        return Proc('{"data": {"id": "ses_x"}}\nHTTP 200')

    def fake_http(*args, **kw):
        seen["http"].append(args)
        return 200, {}

    try:
        with _env({"OPENCODE_V2_NO_SERVICE": None, "OPENCODE_V2_SERVICE_URL": None,
                   "OPENCODE_WAKE_URL": None, "OPENCODE_V2_API_VIA_CLI": None}):
            v2.subprocess.run = fake_run
            v2._http = fake_http
            v2.reset_service_cache()
            status, payload = v2.api_call("GET", "/api/session/ses_x")
            assert status == 200, (status, payload)
            assert not seen["http"], seen["http"]
            assert any(r[:2] == [v2.binary(), "api"] for r in seen["runs"]), seen["runs"]
    finally:
        v2.subprocess.run = real_run
        v2._http = real_http
        v2._service_cache.clear()
        v2._service_cache.update(real_cache)


def test_ac2_failure_names_missing_markers():
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac2f-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        out, logs = _run_dispatch(
            td, ["--heartbeat", hb, "--contract", "implement-handoff"],
            mode="missmarker")
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IDLE, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, result=out, logs=logs, child="ses_stub_valid")
        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=lambda s: None)
        assert rc == 0, rc
        invs = _invs(inv)
        assert len(invs) == 3, invs
        text = invs[2][-1]
        assert "outcome=failure" in text, text
        assert "Handoff" in text, text
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_ac2_abort_names_liveness_basis():
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac2a-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T09:00:00Z START p.md",
        ])
        inv = os.path.join(td, "inv.jsonl")
        missing_db = os.path.join(td, "missing.db")
        cfg = _cfg(obs, hb, child=None, logs=None, liveness_seconds=0)
        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": missing_db, "WAKE_STUB_OUT": inv,
                   "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=lambda s: None)
        assert rc == 0, rc
        invs = _invs(inv)
        assert len(invs) == 3, invs
        text = invs[2][-1]
        assert "outcome=aborted" in text, text
        assert "no heartbeat" in text.lower(), text
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- AC3: rule-1 quiescence gate ---------------------------------------------

def test_ac3_gate_blocks_wake_until_quiescent():
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac3-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IN_FLIGHT, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, logs=None)

        state = {"calls": 0}

        def sleep_hook(_s):
            state["calls"] += 1
            if state["calls"] == 1:
                # the orchestrator had a tool in flight; the wake must not have
                # fired yet
                assert not os.path.exists(inv), "wake fired while in flight"
                # the tool lands -> the session becomes quiescent
                _set_parts(dbp, "ses_orch", IDLE, 2000)

        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=sleep_hook)
        assert rc == 0, rc
        invs = _invs(inv)
        assert len(invs) == 3, invs
        assert "outcome=success" in invs[2][-1], invs
        assert state["calls"] >= 1, state
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- AC3b: mid-generation open step blocks the wake (2026-10-15 latent) ------

def test_ac3b_gate_blocks_mid_generation_open_step():
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac3b-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        # the newest assistant step is open, no tool in flight, time_updated
        # stable across two polls -- the generation-blind predicate read this
        # as quiescent; the revised gate must not.
        _make_db(dbp, [("ses_orch", OPEN_STEP, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, logs=None)

        state = {"calls": 0}

        def sleep_hook(_s):
            state["calls"] += 1
            if state["calls"] >= 2:
                # two stable polls with an open step and still no wake
                assert not os.path.exists(inv), "wake fired mid-generation"
                _set_parts(dbp, "ses_orch", IDLE, 2000)

        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_WAKE_URL": None, "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=sleep_hook)
        assert rc == 0, rc
        invs = _invs(inv)
        assert len(invs) == 3, invs
        assert "outcome=success" in invs[2][-1], invs
        assert state["calls"] >= 2, state
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- AC4: deadline / no-target escalation is durable, not silent --------------

def _deferred_lines(hb):
    return [l for l in _hb_lines(hb) if " WAKE_DEFERRED " in l]


def test_ac4a_deadline_busy_names_gate():
    """AC4(a): deadline forced short with the orchestrator continuously busy --
    zero accepted deliveries, exactly one WAKE_DEFERRED whose reason names the
    gate."""
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac4a-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IN_FLIGHT, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, deadline=1.0, interval=0.3)
        clock = {"t": 0.0}

        def fake_now():
            return clock["t"]

        def fake_sleep(s):
            clock["t"] += s or 0.05

        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_WAKE_URL": None, "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=fake_sleep, now=fake_now)
        assert rc == 0, rc
        assert _invs(inv) == [], "no wake may fire while continuously in flight"
        defers = _deferred_lines(hb)
        assert len(defers) == 1, _hb_lines(hb)
        assert defers[0].endswith("WAKE_DEFERRED success reason=quiescence-gate"), \
            defers
        assert _hb_lines(hb)[-1] == defers[0], _hb_lines(hb)
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_ac4b_no_attach_target_defers_without_spawning():
    """AC4(b): no --wake-url resolvable and env unset -- the observer writes
    WAKE_DEFERRED ... reason=no-attach-target at the first terminal poll and
    never spawns opencode (the legacy ghost vehicle is structurally gone)."""
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac4b-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IDLE, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, wake_url=None, wake_agent="curator")
        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_WAKE_URL": None, "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=lambda s: None)
        assert rc == 0, rc
        assert _invs(inv) == [], "no opencode subprocess may spawn without a target"
        defers = _deferred_lines(hb)
        assert len(defers) == 1, _hb_lines(hb)
        assert defers[0].endswith("WAKE_DEFERRED success reason=no-attach-target"), \
            defers
        assert _hb_lines(hb)[-1] == defers[0], _hb_lines(hb)
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_ac4c_refused_delivery_retries_then_defers():
    """AC4(c): the server refuses (stub exits 1) on every attempt until the
    deadline -- retries are bounded by the deadline and the one final
    WAKE_DEFERRED reason= names the refusal."""
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac4c-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IDLE, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb, deadline=1.0, interval=0.3)
        clock = {"t": 0.0}

        def fake_now():
            return clock["t"]

        def fake_sleep(s):
            clock["t"] += s or 0.05

        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "WAKE_STUB_FAIL": "1", "OPENCODE_WAKE_URL": None,
                   "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=fake_sleep, now=fake_now)
        assert rc == 0, rc
        # the refusal was retried (>=2) but bounded by the deadline (not a spin)
        attempts = len(_invs(inv))
        assert 2 <= attempts <= 8, f"retries not bounded by the deadline: {attempts}"
        defers = _deferred_lines(hb)
        assert len(defers) == 1, _hb_lines(hb)
        assert "reason=" in defers[0], defers
        assert "500" in defers[0], defers
        assert _hb_lines(hb)[-1] == defers[0], _hb_lines(hb)
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- AC7: no status claim without a poll (heartbeat line ownership) ----------

def test_ac7_survey_only_after_child_evidence_then_wake_last():
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-ac7-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            f"{_ts(0)} START p.md",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IDLE, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        cfg = _cfg(obs, hb)

        state = {"calls": 0}

        def sleep_hook(_s):
            state["calls"] += 1
            if state["calls"] == 1:
                # the launch record alone produced no SURVEY: assert that here
                assert sum(1 for l in _hb_lines(hb) if " SURVEY " in l) == 0
                with open(hb, "a", encoding="utf-8") as fh:
                    fh.write(f"{_ts(1)} STEP 1/1 recon\n")
            elif state["calls"] == 2:
                # exactly one SURVEY after the first child-owned line
                assert sum(1 for l in _hb_lines(hb) if " SURVEY " in l) == 1
                with open(hb, "a", encoding="utf-8") as fh:
                    fh.write(f"{_ts(2)} DONE ok\n")

        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=sleep_hook)
        assert rc == 0, rc
        lines = _hb_lines(hb)
        assert sum(1 for l in lines if " SURVEY " in l) == 1, lines
        step_i = next(i for i, l in enumerate(lines) if " STEP " in l)
        survey_i = next(i for i, l in enumerate(lines) if " SURVEY " in l)
        assert survey_i > step_i, lines
        assert lines[-1].endswith("WAKE success"), lines
        assert len(_invs(inv)) == 3, _invs(inv)
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- AC9: RM-059 seam intact -------------------------------------------------

def test_ac9_no_liveness_vocabulary_and_awaiting():
    obs = _load_observe()
    src = open(OBSERVE, encoding="utf-8").read()
    assert "verdict(" not in src, "observer must not compute a liveness verdict"
    assert not re.search(r"\b(STALLED|DEAD|BLOCKING|OK|WARN)\b", src), \
        "observer must not emit the RM-059 liveness vocabulary"
    assert "AWAITING" in src
    assert "has_terminal_result" in src

    hb = {"entries": [("2026-10-15T12:00:00Z", "START", "x")],
          "last_age": 1.0, "repeats": 0}
    assert obs.classify(hb, None, 5.0, 480, False)[0] == "AWAITING"
    assert obs.classify(hb, None, 5000.0, 480, False)[0] == "aborted"


def test_status_hook_snapshot_keeps_one_terminal_wake():
    """RM-069 AC10/AC11: the opt-in status snapshot is a read-only fallback
    surface — it adds no prompt, and the terminal wake stays exactly once."""
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-status-")
    try:
        bin_dir = _stub_bin(td)
        hb = os.path.join(td, "progress.log")
        _write_hb(hb, [
            "# progress: architect dispatch",
            "2026-10-15T12:00:00Z START p.md",
            "2026-10-15T12:00:05Z STEP 1/1 recon",
            "2026-10-15T12:01:00Z DONE ok",
        ])
        dbp = os.path.join(td, "opencode.db")
        _make_db(dbp, [("ses_orch", IDLE, 1000)])
        inv = os.path.join(td, "inv.jsonl")
        status = os.path.join(td, "status.json")
        cfg = _cfg(obs, hb, result=os.path.join(td, "result.md"),
                   logs=os.path.join(td, "logs"),
                   status_file=status)
        with _env({"PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""),
                   "OPENCODE_DB_PATH": dbp, "WAKE_STUB_OUT": inv,
                   "OPENCODE_WAKE_URL": None, "OPENCODE_V2_API_VIA_CLI": "1",
                   "OPENCODE_V2_NO_SERVICE": "1"}):
            rc = obs.run(cfg, sleep=lambda s: None)
        assert rc == 0, rc
        snapshot = json.load(open(status, encoding="utf-8"))
        assert snapshot["outcome"] == "success", snapshot
        assert snapshot["terminal"] is True, snapshot
        assert snapshot["agent"] == "architect", snapshot
        assert snapshot["thresholds"]["stall_seconds"] == 240, snapshot
        assert snapshot["thresholds"]["liveness_seconds"] == 480, snapshot
        # one wake prompt, unchanged by the snapshot
        invs = _invs(inv)
        assert [i[1:3] for i in invs] == [
            ["GET", "/api/session/ses_orch"],
            ["POST", "/api/session/ses_orch/agent"],
            ["POST", "/api/session/ses_orch/prompt"],
        ], invs
        lines = _hb_lines(hb)
        assert len([l for l in lines if " WAKE " in l]) == 1, lines
    finally:
        shutil.rmtree(td, ignore_errors=True)


def test_resumed_attempt_scopes_to_latest_start():
    """2026-12-15: a --session resume appends a second START; the previous
    attempt's BLOCKED / STEP lines must not classify the new attempt."""
    obs = _load_observe()
    hb = {"entries": [
        ("2026-12-14T13:59:29Z", "START", "p.md"),
        ("2026-12-14T13:59:40Z", "STEP", "1/2 recon"),
        ("2026-12-14T13:59:29Z", "BLOCKED", "opencode exited 1"),
        ("2026-12-14T14:00:00Z", "START", "p.md"),
        ("2026-12-14T14:00:25Z", "SURVEY", "running"),
    ]}
    assert obs.terminal_line(hb) is None, "old attempt's BLOCKED must not match"
    assert obs.start_epoch(hb) == obs._parse_ts("2026-12-14T14:00:00Z"), obs.start_epoch(hb)
    assert obs.classify(hb, None, 5.0, 480, False)[0] == "AWAITING"
    assert obs.child_evidence(hb, False) is False, "old attempt's STEP must not count"
    hb["entries"].append(("2026-12-14T14:01:00Z", "DONE", "ok"))
    assert obs.classify(hb, None, 5.0, 480, False)[0] == "success"


def test_session_part_completion_observer_live_shape():
    """AC5: completion observation and orchestrator quiescence consume
    normalized V2 2.4.2 rows — a finished normalized child yields
    (True, True, False); a normalized running-tool orchestrator blocks the
    quiescence gate until final-text/finish rows are stable across two polls."""
    obs = _load_observe()
    td = tempfile.mkdtemp(prefix="observe-normalized-")
    try:
        dbp = os.path.join(td, "opencode.db")
        _make_normalized_db(dbp, [("ses_child", IDLE, 2000),
                                  ("ses_orch", IN_FLIGHT, 1000)])
        with _env({"OPENCODE_DB_PATH": dbp}):
            con = obs.watch_agent.db()
            try:
                child_parts = obs.watch_agent.load_parts(con, "ses_child")
            finally:
                con.close()
            child_types = [d.get("type") for _ms, d in child_parts]
            assert "text" in child_types, \
                f"normalized child text row not exposed: {child_types}"
            child_cfg = types.SimpleNamespace(
                child_session="ses_child", call_seconds=300, loop_repeats=3)
            state = obs._child_db_state(child_cfg)
            assert state == (True, True, False), state
            orch_cfg = types.SimpleNamespace(
                orchestrator_session="ses_orch", call_seconds=300,
                loop_repeats=3)
            qstate = {}
            assert obs.orchestrator_quiescent(orch_cfg, qstate) is False, \
                "normalized running tool must block the quiescence gate"
            _set_normalized_parts(dbp, "ses_orch", IDLE, 2000)
            assert obs.orchestrator_quiescent(orch_cfg, qstate) is False, \
                "first stable poll records the new time_updated"
            assert obs.orchestrator_quiescent(orch_cfg, qstate) is True, \
                "normalized final text + finish opens the gate on the second poll"
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- RM-062 B2–B6: reconciliation sweep --------------------------------------

def _load_reconcile():
    assert os.path.isfile(RECONCILE), \
        "scripts/reconcile_dispatches.py missing (red-first)"
    spec = importlib.util.spec_from_file_location(
        "reconcile_dispatches", RECONCILE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_json(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")


def _recovery(hb, root, **fields):
    rec = {
        "schema_version": 1,
        "run_id": "run-" + hashlib.sha1(
            os.path.basename(hb).encode()).hexdigest()[:12],
        "created_at": _ts(),
        "agent": "architect",
        "cwd": os.path.abspath(root),
        "heartbeat": os.path.abspath(hb),
        "prompt_file": os.path.join(os.path.abspath(root), "prompt.md"),
        "result": os.path.abspath(hb) + ".result.md",
        "logs_dir": os.path.join(os.path.abspath(root), "logs"),
        "dispatch_log": os.path.abspath(hb) + ".dispatch.log",
        "session_file": os.path.abspath(hb) + ".session",
        "worktree": None,
        "branch": None,
        "wake_to": None,
        "wake_agent": None,
        "server_mode": "standalone",
        "child_session": "ses_child",
        "dispatcher": None,
        "opencode": None,
    }
    rec.update(fields)
    return rec


def _recovery_with_pids(hb, root, dispatcher_pid=999001, opencode_pid=999002,
                        **fields):
    return _recovery(
        hb, root,
        dispatcher={"pid": dispatcher_pid, "start_ticks": 1000},
        opencode={"pid": opencode_pid, "start_ticks": 2000},
        **fields)


def _hb_write(path, lines):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _write_hb(path, lines)


def _proc_entry(state="S", start_ticks=1000, argv=None):
    return {"state": state, "start_ticks": start_ticks, "argv": argv or []}


def _finding_for(report, hb):
    target = os.path.abspath(hb)
    for finding in report["findings"]:
        if finding.get("heartbeat") == target:
            return finding
    return None


def _skip_for(report, hb):
    target = os.path.abspath(hb)
    for item in report["skipped"]:
        if item.get("heartbeat") == target:
            return item
    return None


def _make_session_row_db(path, sid, idle_outcome=None, result_text=None):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, model TEXT, title TEXT, "
        "agent TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, "
        "time_updated INTEGER, time_created INTEGER, directory TEXT, "
        "parent_id TEXT, time_idle INTEGER, idle_outcome TEXT)")
    con.execute(
        "CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, "
        "seq INTEGER, time_created INTEGER, time_updated INTEGER, data TEXT)")
    con.execute(
        "INSERT INTO session_v2 (id, model, title, agent, cost, tokens_input, "
        "tokens_output, time_updated, time_created, time_idle, idle_outcome) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (sid, None, "child", "architect", 0, 0, 0, 2000, 1000,
         2000 if idle_outcome else None, idle_outcome))
    if result_text is not None:
        con.execute(
            "INSERT INTO session_message (id, session_id, type, seq, "
            "time_created, time_updated, data) VALUES (?,?,?,?,?,?,?)",
            (f"{sid}-m0", sid, "assistant", 1, 1000, 2000,
             json.dumps({"content": [
                 {"type": "text", "text": result_text},
                 {"type": "step-finish"}]})))
    con.commit()
    con.close()


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo] + list(args),
                          capture_output=True, text=True)


def _init_repo(path):
    subprocess.run(["git", "init", "-b", "main", path], check=True,
                   capture_output=True)
    _git(path, "config", "user.email", "test@test")
    _git(path, "config", "user.name", "test")
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as fh:
        fh.write("init\n")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")


def _make_worktree(repo, name, dirty=False, ahead=False):
    path = os.path.join(repo, ".scratch", "worktrees", name)
    _git(repo, "worktree", "add", "-b", f"dispatch/{name}", path)
    if ahead:
        with open(os.path.join(path, "child.txt"), "w", encoding="utf-8") as fh:
            fh.write("child\n")
        _git(path, "add", "child.txt")
        _git(path, "commit", "-m", "child commit")
    if dirty:
        with open(os.path.join(path, "dirty.txt"), "w", encoding="utf-8") as fh:
            fh.write("uncommitted\n")
    return path, f"dispatch/{name}"


def _scan(rec, root, proc_table, now_epoch=None, db_path=None,
          heartbeats=None):
    return rec.build_report(
        delegation_dir=os.path.join(root, "delegation"),
        logs_dir=os.path.join(root, "logs"),
        db_path=db_path,
        heartbeats=heartbeats,
        proc_table=proc_table,
        now_epoch=now_epoch if now_epoch is not None else time.time())


def test_reconcile_classification_matrix():
    """B2 (RM-062): the sweep deterministically separates
    completed-but-unlanded / interrupted / dead with real temporary
    SQLite/worktree fixtures and injected process evidence."""
    rec = _load_reconcile()
    root = tempfile.mkdtemp(prefix="reconcile-matrix-")
    repo = tempfile.mkdtemp(prefix="reconcile-matrix-repo-")
    try:
        ddir = os.path.join(root, "delegation")
        logs = os.path.join(root, "logs")
        os.makedirs(ddir)
        os.makedirs(logs)
        repo_main = os.path.join(repo, "main")
        os.makedirs(repo_main)
        _init_repo(repo_main)
        wt, branch = _make_worktree(repo_main, "t1", dirty=True)
        dbp = os.path.join(root, "opencode.db")
        _make_session_row_db(dbp, "ses_done", idle_outcome="succeeded")

        # 1. completed-but-unlanded: DONE + non-empty result + dirty worktree
        hb1 = os.path.join(ddir, "a.progress")
        _hb_write(hb1, ["# progress: architect dispatch",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:01:00Z DONE ok"])
        result1 = hb1 + ".result.md"
        with open(result1, "w", encoding="utf-8") as fh:
            fh.write("final result\n")
        _write_json(hb1 + ".recovery.json", _recovery_with_pids(
            hb1, root, child_session="ses_done", result=result1,
            worktree=wt, branch=branch))

        # 2. interrupted: non-terminal/BLOCKED attempt with a child session
        hb2 = os.path.join(ddir, "b.progress")
        _hb_write(hb2, ["# progress: architect dispatch",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:00:05Z STEP 1/1 work",
                        "2026-12-30T10:00:10Z BLOCKED opencode exited 1"])
        _write_json(hb2 + ".recovery.json", _recovery_with_pids(
            hb2, root, child_session="ses_int"))

        # 3. dead: pre-session failure with no child id (legacy fixture)
        hb3 = os.path.join(ddir, "c.progress")
        prompt3 = os.path.join(root, "prompt3.md")
        with open(prompt3, "w", encoding="utf-8") as fh:
            fh.write("x")
        _hb_write(hb3, ["# progress: architect dispatch",
                        f"2026-12-30T10:00:00Z START {prompt3}",
                        "2026-12-30T10:00:10Z BLOCKED opencode exited 1"])
        with open(hb3 + ".dispatch.log", "w", encoding="utf-8") as fh:
            fh.write("dispatch: agent=architect binding=x timeout=unbounded\n"
                     "model=x\n")

        # 4. DONE with empty result and a child id -> interrupted
        hb4 = os.path.join(ddir, "d.progress")
        _hb_write(hb4, ["# progress: architect dispatch",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:01:00Z DONE ok"])
        result4 = hb4 + ".result.md"
        with open(result4, "w", encoding="utf-8") as fh:
            fh.write("")
        _write_json(hb4 + ".recovery.json", _recovery_with_pids(
            hb4, root, child_session="ses_empty", result=result4))

        # 5. DONE with empty result and no child id -> dead
        hb5 = os.path.join(ddir, "e.progress")
        _hb_write(hb5, ["# progress: architect dispatch",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:01:00Z DONE ok"])
        result5 = hb5 + ".result.md"
        with open(result5, "w", encoding="utf-8") as fh:
            fh.write("")
        _write_json(hb5 + ".recovery.json", _recovery_with_pids(
            hb5, root, child_session=None, result=result5))

        report = _scan(rec, root, proc_table={}, db_path=dbp)
        f1 = _finding_for(report, hb1)
        assert f1 is not None and f1["classification"] == \
            "completed-but-unlanded", report
        assert f1["action"] == "land", f1
        assert f1["worktree"] == wt and f1["branch"] == branch, f1

        f2 = _finding_for(report, hb2)
        assert f2 is not None and f2["classification"] == "interrupted", report
        assert f2["action"] == "resume", f2

        f3 = _finding_for(report, hb3)
        assert f3 is not None and f3["classification"] == "dead", report
        assert f3["action"] == "inspect", f3

        f4 = _finding_for(report, hb4)
        assert f4 is not None and f4["classification"] == "interrupted", report
        f5 = _finding_for(report, hb5)
        assert f5 is not None and f5["classification"] == "dead", report
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(repo, ignore_errors=True)


def test_reconcile_latest_attempt_and_wake_claims():
    """B3 (RM-062): a current-attempt accepted WAKE claims the run; an older
    WAKE before the latest START does not; WAKE_DEFERRED stays actionable and
    retains its reason."""
    rec = _load_reconcile()
    root = tempfile.mkdtemp(prefix="reconcile-wake-")
    try:
        ddir = os.path.join(root, "delegation")
        os.makedirs(ddir)

        hb1 = os.path.join(ddir, "claimed.progress")
        _hb_write(hb1, ["# progress: architect dispatch",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:00:05Z STEP 1/1 work",
                        "2026-12-30T10:01:00Z DONE ok",
                        "2026-12-30T10:01:05Z WAKE success"])
        result1 = hb1 + ".result.md"
        with open(result1, "w", encoding="utf-8") as fh:
            fh.write("done\n")
        _write_json(hb1 + ".recovery.json", _recovery_with_pids(
            hb1, root, child_session="ses_claimed", result=result1))

        hb2 = os.path.join(ddir, "old-wake.progress")
        _hb_write(hb2, ["# progress: architect dispatch",
                        "2026-12-30T09:00:00Z START p.md",
                        "2026-12-30T09:01:00Z DONE ok",
                        "2026-12-30T09:01:05Z WAKE success",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:02:00Z DONE ok"])
        result2 = hb2 + ".result.md"
        with open(result2, "w", encoding="utf-8") as fh:
            fh.write("done2\n")
        _write_json(hb2 + ".recovery.json", _recovery_with_pids(
            hb2, root, child_session="ses_new", result=result2))

        hb3 = os.path.join(ddir, "deferred.progress")
        _hb_write(hb3, ["# progress: architect dispatch",
                        "2026-12-30T10:00:00Z START p.md",
                        "2026-12-30T10:01:00Z DONE ok",
                        "2026-12-30T10:01:05Z WAKE_DEFERRED success "
                        "reason=no-attach-target"])
        result3 = hb3 + ".result.md"
        with open(result3, "w", encoding="utf-8") as fh:
            fh.write("done3\n")
        _write_json(hb3 + ".recovery.json", _recovery_with_pids(
            hb3, root, child_session="ses_deferred", result=result3))

        report = _scan(rec, root, proc_table={})
        assert _finding_for(report, hb1) is None, report
        skip1 = _skip_for(report, hb1)
        assert skip1 is not None and skip1["reason"] == "wake-claimed", report

        f2 = _finding_for(report, hb2)
        assert f2 is not None, "an older WAKE before the latest START claimed"
        assert f2["classification"] == "completed-but-unlanded", f2

        f3 = _finding_for(report, hb3)
        assert f3 is not None, "WAKE_DEFERRED must remain actionable"
        wake = f3.get("wake") or {}
        assert wake.get("kind") == "WAKE_DEFERRED", f3
        assert wake.get("reason") == "no-attach-target", f3
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_reconcile_process_liveness_is_conservative():
    """B3 (RM-062): live PID, zombie, start-tick mismatch, unreadable
    start-tick, absent PID, unavailable /proc, observer wake grace, and shared
    service liveness each follow the documented conservative rules."""
    rec = _load_reconcile()
    root = tempfile.mkdtemp(prefix="reconcile-proc-")
    try:
        ddir = os.path.join(root, "delegation")
        os.makedirs(ddir)

        def candidate(name, heartbeat_lines, **rec_fields):
            hb = os.path.join(ddir, name + ".progress")
            _hb_write(hb, heartbeat_lines)
            result = hb + ".result.md"
            with open(result, "w", encoding="utf-8") as fh:
                fh.write("")
            _write_json(hb + ".recovery.json", _recovery_with_pids(
                hb, root, result=result, **rec_fields))
            return hb

        hb_live = candidate("live", [
            "# progress: architect dispatch",
            "2026-12-30T10:00:00Z START p.md",
            "2026-12-30T10:00:10Z BLOCKED exited 1"],
            child_session="ses_live", dispatcher_pid=111, opencode_pid=222)
        hb_zombie = candidate("zombie", [
            "# progress: architect dispatch",
            "2026-12-30T10:00:00Z START p.md"],
            child_session="ses_zombie", dispatcher_pid=311, opencode_pid=322)
        hb_tick = candidate("tick", [
            "# progress: architect dispatch",
            "2026-12-30T10:00:00Z START p.md"],
            child_session="ses_tick", dispatcher_pid=411, opencode_pid=422)
        hb_unreadable = candidate("unreadable", [
            "# progress: architect dispatch",
            "2026-12-30T10:00:00Z START p.md"],
            child_session="ses_unreadable",
            dispatcher_pid=511, opencode_pid=522)
        hb_absent = candidate("absent", [
            "# progress: architect dispatch",
            "2026-12-30T10:00:00Z START p.md"],
            child_session="ses_absent", dispatcher_pid=611, opencode_pid=622)

        proc = {
            111: _proc_entry(start_ticks=1000),
            222: _proc_entry(start_ticks=2000),
            311: _proc_entry(state="Z", start_ticks=1000),
            411: _proc_entry(start_ticks=9999),
            511: _proc_entry(start_ticks=None),
            611: _proc_entry(start_ticks=1),
            622: _proc_entry(start_ticks=2),
        }
        report = _scan(rec, root, proc_table=proc)
        assert _finding_for(report, hb_live) is None, report
        assert _skip_for(report, hb_live)["reason"] == "live-process", report

        fz = _finding_for(report, hb_zombie)
        assert fz is not None and fz["classification"] == "interrupted", \
            (fz, report)
        ft = _finding_for(report, hb_tick)
        assert ft is not None and ft["classification"] == "interrupted", \
            (ft, report)
        assert _finding_for(report, hb_unreadable) is None, report
        assert _skip_for(report, hb_unreadable)["reason"] == \
            "liveness-unknown", report
        fa = _finding_for(report, hb_absent)
        assert fa is not None and fa["classification"] == "interrupted", \
            (fa, report)

        # unavailable /proc -> liveness-unknown (no wake grace configured)
        report_noproc = _scan(rec, root, proc_table=None)
        assert _finding_for(report_noproc, hb_absent) is None, report_noproc
        assert _skip_for(report_noproc, hb_absent)["reason"] == \
            "liveness-unknown", report_noproc

        # pending observer grace: wake configured, no wake line
        root2 = tempfile.mkdtemp(prefix="reconcile-grace-")
        try:
            ddir2 = os.path.join(root2, "delegation")
            os.makedirs(ddir2)
            hb_grace = os.path.join(ddir2, "grace.progress")
            _hb_write(hb_grace, [
                "# progress: architect dispatch",
                f"{_ts(-10)} START p.md",
                f"{_ts(-5)} DONE ok"])
            result_g = hb_grace + ".result.md"
            with open(result_g, "w", encoding="utf-8") as fh:
                fh.write("done\n")
            _write_json(hb_grace + ".recovery.json", _recovery_with_pids(
                hb_grace, root2, child_session="ses_grace", result=result_g,
                wake_to="ses_orch", wake_agent="curator"))
            observer_proc = {
                900: _proc_entry(argv=["python3", "observe_completion.py",
                                       "--heartbeat", os.path.abspath(hb_grace)],
                                 start_ticks=1),
            }
            rep_live_obs = _scan(rec, root2, proc_table=observer_proc)
            assert _finding_for(rep_live_obs, hb_grace) is None, rep_live_obs
            assert _skip_for(rep_live_obs, hb_grace)["reason"] == \
                "wake-pending", rep_live_obs

            # observer liveness unknown + terminal younger than 330s
            rep_recent = _scan(rec, root2, proc_table=None,
                               now_epoch=time.time())
            assert _finding_for(rep_recent, hb_grace) is None, rep_recent
            assert _skip_for(rep_recent, hb_grace)["reason"] == \
                "wake-pending", rep_recent

            # older than 330s -> no grace, liveness unknown from /proc
            rep_old = _scan(rec, root2, proc_table=None,
                            now_epoch=time.time() + 400)
            assert _skip_for(rep_old, hb_grace)["reason"] == \
                "liveness-unknown", rep_old
        finally:
            shutil.rmtree(root2, ignore_errors=True)

        # shared-service client loss is not proof without terminal evidence
        root3 = tempfile.mkdtemp(prefix="reconcile-shared-")
        try:
            ddir3 = os.path.join(root3, "delegation")
            os.makedirs(ddir3)
            hb_shared = os.path.join(ddir3, "shared.progress")
            _hb_write(hb_shared, ["# progress: architect dispatch",
                                  "2026-12-30T10:00:00Z START p.md"])
            _write_json(hb_shared + ".recovery.json", _recovery_with_pids(
                hb_shared, root3, child_session="ses_shared",
                server_mode="shared"))
            dbp = os.path.join(root3, "opencode.db")
            _make_session_row_db(dbp, "ses_shared", idle_outcome=None)
            rep_shared = _scan(rec, root3, proc_table={}, db_path=dbp)
            assert _finding_for(rep_shared, hb_shared) is None, rep_shared
            assert _skip_for(rep_shared, hb_shared)["reason"] == \
                "liveness-unknown", rep_shared
            con = sqlite3.connect(dbp)
            con.execute("UPDATE session_v2 SET idle_outcome='succeeded', "
                        "time_idle=2000 WHERE id='ses_shared'")
            con.commit()
            con.close()
            rep_shared2 = _scan(rec, root3, proc_table={}, db_path=dbp)
            assert _finding_for(rep_shared2, hb_shared) is not None, \
                rep_shared2
        finally:
            shutil.rmtree(root3, ignore_errors=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_reconcile_does_not_guess_run_log_or_landing():
    """B3 (RM-062): legacy run-log correlation requires exactly one
    kind=agent record matching the agent and the terminal heartbeat's exact
    UTC second (never nearest); accepted WAKE claims skip; clean merged
    worktrees are landed, missing evidence is not."""
    rec = _load_reconcile()
    root = tempfile.mkdtemp(prefix="reconcile-runlog-")
    repo = tempfile.mkdtemp(prefix="reconcile-landing-")
    try:
        ddir = os.path.join(root, "delegation")
        logs = os.path.join(root, "logs")
        os.makedirs(ddir)
        os.makedirs(logs)
        terminal_ts_by_name = {
            "exact": "2026-12-30T10:01:00Z",
            "adjacent": "2026-12-30T10:02:00Z",
            "ambiguous": "2026-12-30T10:03:00Z",
            "none": "2026-12-30T10:04:00Z",
        }
        adjacent_ts = "2026-12-30T10:02:01Z"

        def legacy(name, run_records, result_nonempty=True):
            terminal_ts = terminal_ts_by_name[name]
            hb = os.path.join(ddir, name + ".progress")
            prompt_file = os.path.join(root, name + "-prompt.md")
            with open(prompt_file, "w", encoding="utf-8") as fh:
                fh.write("p")
            _hb_write(hb, ["# progress: architect dispatch",
                           f"{terminal_ts} START {prompt_file}",
                           f"{terminal_ts} DONE ok"])
            result = prompt_file + ".result.md"
            if result_nonempty:
                with open(result, "w", encoding="utf-8") as fh:
                    fh.write("ok\n")
            with open(hb + ".dispatch.log", "w", encoding="utf-8") as fh:
                fh.write("dispatch: agent=architect binding=x "
                         "timeout=unbounded\n"
                         f"session_id=ses_{name}\n"
                         f"result={result}\n")
            log_path = os.path.join(logs, f"run-{name}.jsonl")
            with open(log_path, "w", encoding="utf-8") as fh:
                for record in run_records:
                    fh.write(json.dumps(record) + "\n")
            return hb

        base_rec = {"kind": "agent", "agent": "architect", "outcome": "success"}
        hb_exact = legacy("exact", [dict(
            base_rec, ts=terminal_ts_by_name["exact"], run_id="run-exact")])
        hb_adjacent = legacy("adjacent", [dict(
            base_rec, ts=adjacent_ts, run_id="run-adj")])
        hb_ambiguous = legacy("ambiguous", [
            dict(base_rec, ts=terminal_ts_by_name["ambiguous"], run_id="run-a"),
            dict(base_rec, ts=terminal_ts_by_name["ambiguous"], run_id="run-b")])
        hb_none = legacy("none", [])

        report = _scan(rec, root, proc_table={})
        f_exact = _finding_for(report, hb_exact)
        assert f_exact is not None, report
        assert f_exact["run_log"] == os.path.join(logs, "run-exact.jsonl"), \
            f_exact
        f_adj = _finding_for(report, hb_adjacent)
        assert f_adj is not None, report
        assert f_adj.get("run_log") is None, \
            f"nearest-in-time run-log was guessed: {f_adj}"
        f_none = _finding_for(report, hb_none)
        assert f_none is not None and f_none.get("run_log") is None, report
        assert _finding_for(report, hb_ambiguous) is None, report
        assert _skip_for(report, hb_ambiguous)["reason"] == \
            "run-log-ambiguous", report

        # landing: clean merged branch is landed; missing branch is unknown
        repo_main = os.path.join(repo, "main")
        os.makedirs(repo_main)
        _init_repo(repo_main)
        wt_merged, br_merged = _make_worktree(repo_main, "merged")
        wt_ahead, br_ahead = _make_worktree(repo_main, "ahead", ahead=True)
        ddir2 = os.path.join(root, "delegation2")
        os.makedirs(ddir2)
        landing_ts = "2026-12-30T11:01:00Z"

        hb_landed = os.path.join(ddir2, "landed.progress")
        _hb_write(hb_landed, ["# progress: architect dispatch",
                              f"{landing_ts} START p.md",
                              f"{landing_ts} DONE ok"])
        result_l = hb_landed + ".result.md"
        with open(result_l, "w", encoding="utf-8") as fh:
            fh.write("ok\n")
        _write_json(hb_landed + ".recovery.json", _recovery_with_pids(
            hb_landed, root, child_session="ses_landed", result=result_l,
            worktree=wt_merged, branch=br_merged))

        hb_missing = os.path.join(ddir2, "missing.progress")
        _hb_write(hb_missing, ["# progress: architect dispatch",
                               f"{landing_ts} START p.md",
                               f"{landing_ts} DONE ok"])
        result_m = hb_missing + ".result.md"
        with open(result_m, "w", encoding="utf-8") as fh:
            fh.write("ok\n")
        _write_json(hb_missing + ".recovery.json", _recovery_with_pids(
            hb_missing, root, child_session="ses_missing", result=result_m,
            worktree=os.path.join(repo, "nope"), branch="dispatch/nope"))

        hb_ahead = os.path.join(ddir2, "ahead.progress")
        _hb_write(hb_ahead, ["# progress: architect dispatch",
                             f"{landing_ts} START p.md",
                             f"{landing_ts} DONE ok"])
        result_a = hb_ahead + ".result.md"
        with open(result_a, "w", encoding="utf-8") as fh:
            fh.write("ok\n")
        _write_json(hb_ahead + ".recovery.json", _recovery_with_pids(
            hb_ahead, root, child_session="ses_ahead", result=result_a,
            worktree=wt_ahead, branch=br_ahead))

        report2 = rec.build_report(
            delegation_dir=ddir2, logs_dir=logs, db_path=None,
            proc_table={}, now_epoch=time.time())
        assert _finding_for(report2, hb_landed) is None, report2
        assert _skip_for(report2, hb_landed)["reason"] == "landed", report2
        f_missing = _finding_for(report2, hb_missing)
        assert f_missing is not None, report2
        assert f_missing["classification"] == "completed-but-unlanded", \
            f_missing
        f_ahead = _finding_for(report2, hb_ahead)
        assert f_ahead is not None and f_ahead["classification"] == \
            "completed-but-unlanded", f_ahead
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(repo, ignore_errors=True)


def test_reconcile_cli_json_and_human():
    """B4 (RM-062): CLI JSON + human reports, exit 0 with findings, exit 2 on
    usage error, explicit degradation, and absent default dir clean scan."""
    rec = _load_reconcile()  # noqa: F841 - red-first module presence check
    root = tempfile.mkdtemp(prefix="reconcile-cli-")
    try:
        ddir = os.path.join(root, "delegation")
        logs = os.path.join(root, "logs")
        os.makedirs(ddir)
        os.makedirs(logs)
        hb = os.path.join(ddir, "one.progress")
        _hb_write(hb, ["# progress: architect dispatch",
                       "2026-12-30T10:00:00Z START p.md",
                       "2026-12-30T10:01:00Z DONE ok"])
        result = hb + ".result.md"
        with open(result, "w", encoding="utf-8") as fh:
            fh.write("done\n")
        _write_json(hb + ".recovery.json", _recovery_with_pids(
            hb, root, child_session="ses_one", result=result,
            run_id="run-one"))
        env = dict(os.environ)
        env["OPENCODE_DB_PATH"] = os.path.join(root, "missing.db")
        env["OPENCODE_V2_NO_SERVICE"] = "1"
        proc = subprocess.run(
            [sys.executable, RECONCILE, "--delegation-dir", ddir,
             "--logs-dir", logs, "--db", os.path.join(root, "missing.db"),
             "--json"],
            capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert proc.returncode == 0, (proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        assert payload["schema_version"] == 1, payload
        for key in ("ts", "status", "findings", "skipped"):
            assert key in payload, payload
        assert payload["status"] == "ok", payload
        assert len(payload["findings"]) == 1, payload
        finding = payload["findings"][0]
        for key in ("classification", "agent", "child_session", "heartbeat",
                    "result", "run_log", "worktree", "branch", "evidence",
                    "action", "run_id", "wake", "process_evidence",
                    "terminal_evidence"):
            assert key in finding, (key, finding)
        assert finding["classification"] == "completed-but-unlanded", finding
        assert finding["action"] == "land", finding
        assert finding["run_id"] == "run-one", finding

        human = subprocess.run(
            [sys.executable, RECONCILE, "--delegation-dir", ddir,
             "--logs-dir", logs, "--db", os.path.join(root, "missing.db")],
            capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert human.returncode == 0, (human.returncode, human.stderr)
        lines = [l for l in human.stdout.splitlines() if l.strip()]
        assert lines[-1] == (
            "RECONCILE findings=1 completed-but-unlanded=1 interrupted=0 "
            "dead=0 skipped=0"), lines[-1]
        text = human.stdout
        for token in ("completed-but-unlanded", "architect", "ses_one",
                      os.path.abspath(hb), os.path.abspath(result),
                      "action=land"):
            assert token in text, (token, text)

        usage = subprocess.run(
            [sys.executable, RECONCILE, "--no-such-flag"],
            capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert usage.returncode == 2, (usage.returncode, usage.stderr)

        # explicit degradation: malformed recovery record is visible
        deg_root = tempfile.mkdtemp(prefix="reconcile-degraded-")
        try:
            ddir2 = os.path.join(deg_root, "delegation")
            os.makedirs(ddir2)
            hb2 = os.path.join(ddir2, "bad.progress")
            _hb_write(hb2, ["# progress: architect dispatch",
                            "2026-12-30T10:00:00Z START p.md"])
            with open(hb2 + ".recovery.json", "w", encoding="utf-8") as fh:
                fh.write("{not valid json")
            degraded = subprocess.run(
                [sys.executable, RECONCILE, "--delegation-dir", ddir2,
                 "--logs-dir", logs, "--db", os.path.join(deg_root, "m.db"),
                 "--json"],
                capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
            assert degraded.returncode == 0, (degraded.returncode,
                                              degraded.stderr)
            payload2 = json.loads(degraded.stdout)
            assert payload2["status"] == "degraded", payload2
            assert payload2["skipped"], payload2
            assert any(s.get("reason") == "malformed-recovery"
                       for s in payload2["skipped"]), payload2
        finally:
            shutil.rmtree(deg_root, ignore_errors=True)

        # absent default delegation directory is a clean empty scan
        absent = subprocess.run(
            [sys.executable, RECONCILE, "--delegation-dir",
             os.path.join(root, "absent"), "--logs-dir", logs,
             "--db", os.path.join(root, "missing.db"), "--json"],
            capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        assert absent.returncode == 0, (absent.returncode, absent.stderr)
        payload3 = json.loads(absent.stdout)
        assert payload3["status"] == "ok", payload3
        assert payload3["findings"] == [] and payload3["skipped"] == [], \
            payload3
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_reconcile_inputs_and_session_db_are_read_only():
    """B4 (RM-062): the session DB is opened through a file:?mode=ro URI,
    every fixture/DB/run-log/recovery hash is unchanged, there are no wake API
    calls, no terminating signals, and no git mutations."""
    rec = _load_reconcile()
    root = tempfile.mkdtemp(prefix="reconcile-ro-")
    repo = tempfile.mkdtemp(prefix="reconcile-ro-repo-")
    try:
        ddir = os.path.join(root, "delegation")
        logs = os.path.join(root, "logs")
        os.makedirs(ddir)
        os.makedirs(logs)
        repo_main = os.path.join(repo, "main")
        os.makedirs(repo_main)
        _init_repo(repo_main)
        wt, branch = _make_worktree(repo_main, "t1", dirty=True)
        dbp = os.path.join(root, "opencode.db")
        _make_session_row_db(dbp, "ses_ro", idle_outcome="succeeded")

        hb = os.path.join(ddir, "ro.progress")
        _hb_write(hb, ["# progress: architect dispatch",
                       "2026-12-30T10:00:00Z START p.md",
                       "2026-12-30T10:01:00Z DONE ok"])
        result = hb + ".result.md"
        with open(result, "w", encoding="utf-8") as fh:
            fh.write("done\n")
        session_file = hb + ".session"
        with open(session_file, "w", encoding="utf-8") as fh:
            fh.write("session_id=ses_ro\n")
        dispatch_log = hb + ".dispatch.log"
        with open(dispatch_log, "w", encoding="utf-8") as fh:
            fh.write("dispatch: agent=architect\n")
        _write_json(hb + ".recovery.json", _recovery_with_pids(
            hb, root, child_session="ses_ro", result=result,
            session_file=session_file, dispatch_log=dispatch_log,
            worktree=wt, branch=branch))
        run_log = os.path.join(logs, "run-2026-12-30.jsonl")
        with open(run_log, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "kind": "agent", "agent": "architect", "outcome": "success",
                "ts": "2026-12-30T10:01:00Z", "run_id": "run-ro"}) + "\n")

        files = [hb, result, session_file, dispatch_log, hb + ".recovery.json",
                 run_log, dbp]
        before = {p: hashlib.sha256(open(p, "rb").read()).hexdigest()
                  for p in files}

        db_uris = []
        real_sqlite_connect = sqlite3.connect

        def spy_connect(database, *args, **kwargs):
            db_uris.append((str(database), kwargs.get("uri")))
            return real_sqlite_connect(database, *args, **kwargs)

        git_calls = []
        real_run = subprocess.run

        def spy_run(argv, *args, **kwargs):
            git_calls.append((list(argv), kwargs.get("env")))
            return real_run(argv, *args, **kwargs)

        kill_calls = []
        real_kill = os.kill

        def spy_kill(pid, sig):
            kill_calls.append((pid, sig))
            return real_kill(pid, sig)

        wake_calls = []

        def forbid_wake(*args, **kwargs):
            wake_calls.append((args, kwargs))
            raise AssertionError("wake API called by the sweep")

        saved_api = (rec.v2.api_call, rec.v2.session_prompt,
                     rec.v2.session_switch_agent, rec.v2.session_interrupt,
                     rec.v2.service_url)
        sqlite3.connect = spy_connect
        subprocess.run = spy_run
        os.kill = spy_kill
        rec.v2.api_call = forbid_wake
        rec.v2.session_prompt = forbid_wake
        rec.v2.session_switch_agent = forbid_wake
        rec.v2.session_interrupt = forbid_wake
        rec.v2.service_url = forbid_wake
        try:
            report = rec.build_report(
                delegation_dir=ddir, logs_dir=logs, db_path=dbp,
                proc_table={}, now_epoch=time.time())
        finally:
            sqlite3.connect = real_sqlite_connect
            subprocess.run = real_run
            os.kill = real_kill
            (rec.v2.api_call, rec.v2.session_prompt,
             rec.v2.session_switch_agent, rec.v2.session_interrupt,
             rec.v2.service_url) = saved_api

        assert _finding_for(report, hb) is not None, report
        assert any(str(db) == f"file:{dbp}?mode=ro" and uri is True
                   for db, uri in db_uris), db_uris
        assert not wake_calls, wake_calls
        assert all(sig == 0 for _pid, sig in kill_calls), kill_calls
        for argv, env in git_calls:
            if "-C" in argv and "git" in argv[0]:
                assert argv[3] in ("status", "merge-base", "rev-parse",
                                   "symbolic-ref", "worktree", "branch",
                                   "for-each-ref"), argv
                assert "commit" not in argv and "checkout" not in argv, argv
                assert "reset" not in argv and "clean" not in argv, argv
                if env is not None:
                    assert env.get("GIT_OPTIONAL_LOCKS") == "0", argv
        after = {p: hashlib.sha256(open(p, "rb").read()).hexdigest()
                 for p in files}
        assert before == after, (before, after)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(repo, ignore_errors=True)


def test_reconcile_docs_and_adr_contract():
    """B6 (RM-062): reference/subagent-supervision.md carries the invocation,
    class predicates, wake/liveness rules and durability ceiling; ADR-0018 is
    indexed as accepted."""
    sup_path = os.path.join(REPO, "reference", "subagent-supervision.md")
    adr_path = os.path.join(
        REPO, "docs", "ADRs", "ADR-0018-detached-dispatch-durability.md")
    readme_path = os.path.join(REPO, "docs", "ADRs", "README.md")
    assert os.path.isfile(adr_path), "ADR-0018 missing"
    sup = open(sup_path, encoding="utf-8").read()
    adr = open(adr_path, encoding="utf-8").read()
    readme = open(readme_path, encoding="utf-8").read()
    sup_flat = " ".join(sup.lower().split())
    adr_flat = " ".join(adr.lower().split())

    assert ("python3 scripts/reconcile_dispatches.py --delegation-dir "
            ".scratch/delegation --logs-dir logs") in sup, sup
    for cls in ("completed-but-unlanded", "interrupted", "dead"):
        assert cls in sup_flat, cls
        assert cls in adr_flat, cls
    assert "mode=ro" in sup_flat, sup
    assert "no automatic" in sup_flat or "does not" in sup_flat, sup
    assert "resume" in sup_flat and "land" in sup_flat, sup
    assert "exactly-once" in sup_flat, sup
    assert "multi-phase" in sup_flat, sup
    assert "multi-phase" in adr_flat, adr
    assert "rm-064" in adr_flat, adr
    assert "accepted" in adr_flat, adr
    assert "guarantee" in adr_flat and "non-guarantee" in adr_flat, adr
    assert "[ADR-0018](ADR-0018-detached-dispatch-durability.md)" in readme, \
        readme
    assert "accepted" in readme.lower(), readme


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"PASS  {test.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL  {test.__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
