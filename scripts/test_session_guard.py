#!/usr/bin/env python3
"""Tests for scripts/session_guard.py (plan session-guard-fail-fast) —
offline, no real DB, no network.

One test per acceptance criterion AC1–AC10 (AC11–AC13 are docs/CI/smoke
checks outside this suite). Run: python3 scripts/test_session_guard.py
"""
import importlib.util
import inspect
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
GUARD = os.path.join(HERE, "session_guard.py")
LOG_RUN = os.path.join(REPO, "skills", "observing-runs", "scripts", "log_run.py")

T0 = 1791388100000  # fixed ms epoch anchor (2026-10-07T11:48:20Z-ish)


def _load_guard():
    """Load scripts/session_guard.py; every AC fails naming its absence
    until the module exists (red-first, pre-implementation)."""
    if not os.path.isfile(GUARD):
        raise AssertionError(
            "scripts/session_guard.py missing — session-tree guard not implemented")
    spec = importlib.util.spec_from_file_location("session_guard", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- fixture DB --------------------------------------------------------------

def _make_db(path, sessions, messages=(), parts=()):
    """Minimal V2-shaped fixture (`session_v2` + `session_message`)."""
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT,"
        " title TEXT, agent TEXT, directory TEXT, model TEXT, cost REAL,"
        " tokens_input INTEGER, tokens_output INTEGER, time_created INTEGER,"
        " time_updated INTEGER, time_idle INTEGER, idle_outcome TEXT)")
    con.execute(
        "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT,"
        " type TEXT, seq INTEGER, time_created INTEGER, time_updated INTEGER,"
        " data TEXT)")
    for s in sessions:
        con.execute(
            "INSERT INTO session_v2 (id, parent_id, title, agent, directory,"
            " time_created, time_updated) VALUES (?,?,?,?,?,?,?)",
            (s["id"], s.get("parent_id"), s.get("title", ""), s.get("agent"),
             s.get("directory", "/tmp/repo"), s.get("time_created", T0),
             s.get("time_updated", T0)))
    by_message = {}
    for m in messages:
        by_message[m["id"]] = {"content": []}
    for p in parts:
        body = by_message.setdefault(p.get("message_id"),
                                     {"content": []})
        d = p["data"]
        t = (d.get("type") or "").replace("_", "-")
        if t == "text":
            body["content"].append({"type": "text", "text": d.get("text") or ""})
        elif t == "reasoning":
            body["content"].append({"type": "reasoning",
                                    "text": d.get("text") or ""})
        elif t == "tool":
            body["content"].append({"type": "tool", "name": d.get("tool"),
                                    "state": d.get("state") or {}})
        elif t == "step-finish":
            body["finish"] = "stop"
    seq = 0
    for m in messages:
        seq += 1
        con.execute(
            "INSERT INTO session_message (id, session_id, type, seq,"
            " time_created, time_updated, data) VALUES (?,?,?,?,?,?,?)",
            (m["id"], m["session_id"], m.get("role", "assistant"), seq,
             m.get("time_created", T0), m.get("time_updated", T0),
             json.dumps(by_message.get(m["id"], {"content": []}))))
    con.commit()
    con.close()


def _make_normalized_db(path, sessions, messages=(), parts=()):
    """Opt-in real-2.4.2 fixture: assistant `session_message` rows carry an
    empty inline `content` and parts live in `session_part` keyed by
    `message_id`/`ordinal`. Existing inline `_make_db` fixtures stay
    unchanged."""
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT,"
        " title TEXT, agent TEXT, directory TEXT, model TEXT, cost REAL,"
        " tokens_input INTEGER, tokens_output INTEGER, time_created INTEGER,"
        " time_updated INTEGER, time_idle INTEGER, idle_outcome TEXT)")
    con.execute(
        "CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT,"
        " type TEXT, seq INTEGER, time_created INTEGER, time_updated INTEGER,"
        " data TEXT)")
    con.execute(
        "CREATE TABLE session_part (message_id TEXT, session_id TEXT,"
        " ordinal INTEGER, type TEXT, call_id TEXT, time_created INTEGER,"
        " time_updated INTEGER, data TEXT)")
    for s in sessions:
        con.execute(
            "INSERT INTO session_v2 (id, parent_id, title, agent, directory,"
            " time_created, time_updated) VALUES (?,?,?,?,?,?,?)",
            (s["id"], s.get("parent_id"), s.get("title", ""), s.get("agent"),
             s.get("directory", "/tmp/repo"), s.get("time_created", T0),
             s.get("time_updated", T0)))
    for m in messages:
        data = dict(m.get("data") or {})
        if m.get("role", "assistant") == "assistant":
            data.setdefault("content", [])
        if m.get("finish"):
            data["finish"] = m["finish"]
        con.execute(
            "INSERT INTO session_message (id, session_id, type, seq,"
            " time_created, time_updated, data) VALUES (?,?,?,?,?,?,?)",
            (m["id"], m["session_id"], m.get("role", "assistant"),
             m.get("seq", 1), m.get("time_created", T0),
             m.get("time_updated", T0), json.dumps(data)))
    for p in parts:
        data = p["data"]
        con.execute(
            "INSERT INTO session_part (message_id, session_id, ordinal, type,"
            " call_id, time_created, time_updated, data)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (p["message_id"], p["session_id"], p.get("ordinal", 0),
             data.get("type") or p.get("type") or "", p.get("call_id"),
             p.get("time_created", T0), p.get("time_updated", T0),
             json.dumps(data)))
    con.commit()
    con.close()


def _result_session(sid, parent_id, text, created=T0, title="Review PR 9",
                   agent="reviewer", make_result=True, terminal=True):
    """A child session with one assistant message + its result text part.

    `text=None` -> empty result (no text part). `terminal=True` (default)
    appends the `step-finish` part a COMPLETED assistant turn carries after
    its final text (`step-start -> reasoning -> text -> step-finish`); a
    text part WITHOUT `step-finish` models an unfinished turn (streaming or
    hung), so pass `terminal=False` for those shapes (AC11)."""
    sessions = [{"id": sid, "parent_id": parent_id, "title": title,
                 "agent": agent, "time_created": created,
                 "time_updated": created + 1000}]
    messages = [{"id": sid + "-m1", "session_id": sid, "role": "assistant",
                 "time_created": created + 500, "time_updated": created + 500}]
    parts = []
    if make_result and text is not None:
        parts.append({"id": sid + "-p1", "message_id": sid + "-m1",
                      "session_id": sid, "time_created": created + 600,
                      "time_updated": created + 600,
                      "data": {"type": "text", "text": text}})
    if terminal and make_result:
        parts.append({"id": sid + "-pf", "message_id": sid + "-m1",
                      "session_id": sid, "time_created": created + 650,
                      "time_updated": created + 650,
                      "data": {"type": "step-finish"}})
    return sessions, messages, parts


def _scan(g, dbp, root_id, **opts):
    con = g.connect(dbp)
    try:
        nodes = g.enumerate_tree(con, root_id, max_depth=opts.pop("max_depth", 2))
        return g.detect_patterns(con, nodes, **opts)
    finally:
        con.close()


def _patterns(hits):
    return sorted({h["pattern"] for h in hits})


def _pid_dead(pid):
    """True when pid is gone or a terminated zombie (post-kill before reap)."""
    try:
        os.kill(pid, 0)
    except OSError:
        return True
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split()[2] == "Z"
    except (OSError, IndexError):
        return True


def _hits(hits, pattern):
    return [h for h in hits if h["pattern"] == pattern]


# --- AC1: tree enumeration ---------------------------------------------------

def test_tree_enumeration_depth_cap():
    """AC1: reports exactly the root's descendants (depth <= 2), excludes
    unrelated roots and depth-3 nodes."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-tree-")
    try:
        dbp = os.path.join(work, "opencode.db")
        rows = [
            {"id": "root", "parent_id": None, "title": "orchestrator"},
            {"id": "c1", "parent_id": "root", "title": "child one"},
            {"id": "c2", "parent_id": "root", "title": "child two"},
            {"id": "gc", "parent_id": "c1", "title": "grandchild"},
            {"id": "ggc", "parent_id": "gc", "title": "great-grandchild"},
            {"id": "u", "parent_id": None, "title": "unrelated root"},
            {"id": "uc", "parent_id": "u", "title": "unrelated child"},
        ]
        _make_db(dbp, rows)
        con = g.connect(dbp)
        try:
            nodes = g.enumerate_tree(con, "root", max_depth=2)
        finally:
            con.close()
        ids = {n["id"] for n in nodes}
        depth = {n["id"]: n["depth"] for n in nodes}
        assert ids == {"root", "c1", "c2", "gc"}, ids
        assert "ggc" not in ids, "depth-3 node leaked past the cap"
        assert "u" not in ids and "uc" not in ids, "unrelated tree included"
        assert depth["root"] == 0 and depth["gc"] == 2, depth
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC2: empty-result detection ---------------------------------------------

def test_empty_result_detection():
    """AC2: empty final text AND contract-marker misses both match
    `empty-result`; a marker-complete result does not."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-empty-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s1, m1, p1 = _result_session("empty1", "root", text=None)
        s2, m2, p2 = _result_session("malformed1", "root", text="LGTM, all good.")
        s3, m3, p3 = _result_session(
            "clean1", "root",
            text="## Findings\nnone material\n## Recommendation\nmerge")
        _make_db(dbp, [root] + s1 + s2 + s3, m1 + m2 + m3, p1 + p2 + p3)
        hits = _scan(g, dbp, "root", contract="council-lens")
        empty = _hits(hits, "empty-result")
        named = {sid for h in empty for sid in h["sessions"]}
        assert named == {"empty1", "malformed1"}, (named, _patterns(hits))
        assert any("empty1" in str(h.get("evidence", "")) for h in empty), empty
        assert not any("clean1" in str(h.get("evidence", "")) for h in empty)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC3: permission-auto-reject detection -----------------------------------

def test_permission_auto_reject_detection():
    """AC3: an external_directory auto-reject matches `permission-auto-reject`
    (more specific than generic `empty-result`) and names the denied path."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-perm-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s1, m1, p1 = _result_session("denied1", "root", text=None)
        p1.append({
            "id": "denied1-p2", "message_id": "denied1-m1",
            "session_id": "denied1", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "bash",
                     "state": {"status": "error",
                               "output": "permission requested: external_directory"
                                         " (/tmp/audit-report-*); auto-rejecting"}}})
        _make_db(dbp, [root] + s1, m1, p1)
        hits = _scan(g, dbp, "root")
        assert "permission-auto-reject" in _patterns(hits), _patterns(hits)
        hit = _hits(hits, "permission-auto-reject")[0]
        assert "denied1" in hit["sessions"], hit
        assert "/tmp/audit-report-*" in str(hit.get("evidence", "")), hit
        assert "--allow-dirs" in str(hit.get("evidence", "")), \
            "evidence must carry the --allow-dirs recovery hint (plan registry)"
        assert not _hits(hits, "empty-result"), \
            "the denial explains the empty result; generic empty must not shadow it"
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC4: identical-retry-loop ----------------------------------------------

def test_identical_retry_loop():
    """AC4: >=2 identical relaunches of the same agent+prompt after failures
    match `identical-retry-loop` with abort as the default action."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-retry-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        title = "Review PR 16 CI verify"
        s1, m1, p1 = _result_session("try1", "root", text=None,
                                     created=T0, title=title, agent="reviewer")
        s2, m2, p2 = _result_session("try2", "root", text=None,
                                     created=T0 + 5 * 60 * 1000,
                                     title=title, agent="reviewer")
        s3, m3, p3 = _result_session("try3", "root", text=None,
                                     created=T0 + 10 * 60 * 1000,
                                     title=title, agent="reviewer")
        s4, m4, p4 = _result_session("other", "root", text=None,
                                     created=T0, title="Review PR 17 docs records",
                                     agent="reviewer")
        _make_db(dbp, [root] + s1 + s2 + s3 + s4, m1 + m2 + m3 + m4,
                 p1 + p2 + p3 + p4)
        hits = _scan(g, dbp, "root", contract="council-lens",
                     retry_cap=2, retry_window_min=30)
        loops = _hits(hits, "identical-retry-loop")
        assert loops, _patterns(hits)
        assert set(loops[0]["sessions"]) >= {"try1", "try2", "try3"}, loops
        assert loops[0].get("action") == "abort", loops
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC5: liveness reuse -----------------------------------------------------

def test_liveness_reuse():
    """AC5: a quiet gap > --call-seconds yields `blocking-wait` and an old
    last event yields `stalled`, produced through the imported
    watch_agent.analyze_session/verdict — no second liveness implementation."""
    g = _load_guard()
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import watch_agent as watch  # noqa: F401 - shared sys.modules for identity
    assert getattr(g, "watch", None) is not None and \
        g.watch.analyze_session is watch.analyze_session, \
        "guard must reuse watch_agent.analyze_session, not reimplement it"
    work = tempfile.mkdtemp(prefix="guard-live-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        # no result text: a genuinely hung child. A child WITH a completed
        # result is `done` under the lifecycle fix (AC2/AC5), not stalled, so
        # it can no longer exercise the stalled path here.
        s1, m1, p1 = _result_session("stuck1", "root", text=None, created=T0)
        # two tool calls 400s apart -> invisible blocking black box
        # V2 carries per-message times: model the two calls as separate
        # assistant messages so the quiet gap is representable.
        m1.append({"id": "stuck1-m2", "session_id": "stuck1",
                   "role": "assistant", "time_created": T0 + 2000,
                   "time_updated": T0 + 2000})
        m1.append({"id": "stuck1-m3", "session_id": "stuck1",
                   "role": "assistant", "time_created": T0 + 402000,
                   "time_updated": T0 + 402000})
        p1.append({"id": "stuck1-p2", "message_id": "stuck1-m2",
                   "session_id": "stuck1", "time_created": T0 + 2000,
                   "time_updated": T0 + 2000,
                   "data": {"type": "tool", "tool": "shell",
                            "state": {"status": "completed",
                                      "input": {"command": "pytest -q"}}}})
        p1.append({"id": "stuck1-p3", "message_id": "stuck1-m3",
                   "session_id": "stuck1", "time_created": T0 + 402000,
                   "time_updated": T0 + 402000,
                   "data": {"type": "tool", "tool": "shell",
                            "state": {"status": "completed",
                                      "input": {"command": "pytest -q"}}}})
        _make_db(dbp, [root] + s1, m1, p1)
        # now = 10 min after the last event: last-event age 600s > stall 240s
        now = (T0 + 402000) / 1000 + 700
        hits = _scan(g, dbp, "root", call_seconds=300, stall_seconds=240,
                     now=now, contract="council-lens")
        patterns = _patterns(hits)
        assert "blocking-wait" in patterns, patterns
        assert "stalled" in patterns, patterns
        assert "stuck1" in _hits(hits, "blocking-wait")[0]["sessions"]
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC6: wave-failure -------------------------------------------------------

def test_wave_failure():
    """AC6: >= wave-ratio (0.6) of a dispatch wave failing with a shared
    pattern matches `wave-failure`; 2/5 does not."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-wave-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        sessions, messages, parts = [], [], []
        for i in range(5):
            text = None if i < 3 else "## Findings\nok\n## Recommendation\nmerge"
            s, m, p = _result_session(f"rev{i}", "root", text=text,
                                      created=T0 + i * 2000,
                                      title=f"Review PR {16 + i}",
                                      agent="reviewer")
            sessions += s
            messages += m
            parts += p
        _make_db(dbp, [root] + sessions, messages, parts)
        hits = _scan(g, dbp, "root", contract="council-lens", wave_ratio=0.6)
        waves = _hits(hits, "wave-failure")
        assert waves, _patterns(hits)
        assert waves[0].get("action") == "abort", waves
        assert set(waves[0]["sessions"]) >= {"rev0", "rev1", "rev2"}, waves

        # control: 2 of 5 empty -> below the ratio
        dbp2 = os.path.join(work, "opencode2.db")
        sessions, messages, parts = [], [], []
        for i in range(5):
            text = None if i < 2 else "## Findings\nok\n## Recommendation\nmerge"
            s, m, p = _result_session(f"rv{i}", "root", text=text,
                                      created=T0 + i * 2000,
                                      title=f"Review PR {26 + i}",
                                      agent="reviewer")
            sessions += s
            messages += m
            parts += p
        _make_db(dbp2, [root] + sessions, messages, parts)
        hits2 = _scan(g, dbp2, "root", contract="council-lens", wave_ratio=0.6)
        assert not _hits(hits2, "wave-failure"), _patterns(hits2)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC7: budget-exceeded ----------------------------------------------------

def test_budget_exceeded():
    """AC7: tree wall clock beyond --budget-minutes matches `budget-exceeded`;
    0 disables the check."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-budget-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        _make_db(dbp, [root])
        now = T0 / 1000 + 50 * 60  # 50 minutes in
        hits = _scan(g, dbp, "root", budget_minutes=45, now=now)
        budget = _hits(hits, "budget-exceeded")
        assert budget, _patterns(hits)
        assert budget[0].get("action") == "abort", budget
        hits0 = _scan(g, dbp, "root", budget_minutes=0, now=now)
        assert not _hits(hits0, "budget-exceeded"), _patterns(hits0)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC8: abort mechanics (wrap) --------------------------------------------

def test_abort_mechanics_wrap():
    """AC8: an abort-class pattern in --wrap mode kills the owned root process
    group, writes the ABORT sentinel (pattern, evidence, UTC ts, root id),
    emits exactly one kind=agent outcome=stopped run-log record naming the
    pattern, and exits 5."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-abort-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        title = "Review PR 16 CI verify"
        s1, m1, p1 = _result_session("try1", "root", text=None, created=T0,
                                     title=title)
        s2, m2, p2 = _result_session("try2", "root", text=None,
                                     created=T0 + 5 * 60 * 1000, title=title)
        s3, m3, p3 = _result_session("try3", "root", text=None,
                                     created=T0 + 10 * 60 * 1000, title=title)
        _make_db(dbp, [root] + s1 + s2 + s3, m1 + m2 + m3, p1 + p2 + p3)
        sentinel = os.path.join(work, "ABORT.root")
        logs_dir = os.path.join(work, "logs")
        os.makedirs(logs_dir)
        pidfile = os.path.join(work, "wrapped.pid")
        gpidfile = os.path.join(work, "wrapped-gchild.pid")
        # now = 20 min after the wave: retry-loop fires, budget (45) does not
        fixed_now = T0 / 1000 + 20 * 60
        proc = subprocess.Popen(
            [sys.executable, GUARD, "--root", "root", "--watch", "1",
             "--retry-cap", "2", "--retry-window-min", "30",
             "--watermark-ms", str(T0),
             "--sentinel", sentinel, "--logs-dir", logs_dir, "--json",
             "--fixed-now", str(fixed_now), "--db", dbp,
             # leader + a grandchild in the same process group: a plain
             # os.kill(leader) would strand the grandchild (review finding 2)
             "--wrap", "--", "bash", "-c",
             'echo $$ > "$1"; sleep 60 & echo $! > "$2"; wait',
             "bash", pidfile, gpidfile],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ, "OPENCODE_DB_PATH": dbp}, start_new_session=True)
        rc = proc.wait(timeout=30)
        out, err = proc.communicate(timeout=5)
        assert rc == 5, (rc, out, err)
        assert os.path.isfile(sentinel), "ABORT sentinel not written"
        rec = json.load(open(sentinel))
        assert rec["pattern"] == "identical-retry-loop", rec
        assert rec["root_session_id"] == "root", rec
        assert rec.get("evidence"), rec
        assert rec["sessions"], rec
        assert rec["ts"].endswith("Z"), rec
        # wrapped leader AND its grandchild are dead (process-group kill)
        for label, pf in (("leader", pidfile), ("grandchild", gpidfile)):
            for _ in range(20):
                if os.path.isfile(pf):
                    break
                time.sleep(0.1)
            assert os.path.isfile(pf), \
                f"wrapped {label} pid handshake missing ({pf}) — kill raced startup"
        wrapped_pid = int(open(pidfile).read().strip())
        gchild_pid = int(open(gpidfile).read().strip())
        time.sleep(0.2)
        assert _pid_dead(wrapped_pid), \
            f"wrapped root pid {wrapped_pid} survived the abort"
        assert _pid_dead(gchild_pid), \
            f"grandchild pid {gchild_pid} survived the group abort"
        records = []
        for name in sorted(os.listdir(logs_dir)):
            if name.endswith(".jsonl"):
                with open(os.path.join(logs_dir, name)) as fh:
                    records += [json.loads(l) for l in fh if l.strip()]
        assert len(records) == 1, records
        assert records[0]["kind"] == "agent", records
        assert records[0]["outcome"] == "stopped", records
        assert "identical-retry-loop" in (records[0].get("detail") or ""), records
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- AC9: observe-mode safety ------------------------------------------------

def test_observe_mode_safety():
    """AC9: observe mode never kills (sentinel + non-zero exit only);
    --kill-root --root-pid kills exactly that pid's group and exits 5."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-obs-")
    victim = None
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        _make_db(dbp, [root])
        now = T0 / 1000 + 50 * 60
        sentinel = os.path.join(work, "ABORT.root")
        logs_dir = os.path.join(work, "logs")
        os.makedirs(logs_dir)
        victim = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            start_new_session=True)
        # budget abort-class, observe mode: no kill authority
        r = subprocess.run(
            [sys.executable, GUARD, "--root", "root", "--once",
             "--budget-minutes", "45", "--watermark-ms", str(T0),
             "--sentinel", sentinel,
             "--logs-dir", logs_dir, "--json",
             "--fixed-now", str(now), "--db", dbp],
            capture_output=True, text=True, timeout=30)
        assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
        assert r.returncode != 5, "observe mode without kill authority must not report abort-performed"
        assert os.path.isfile(sentinel), r
        assert victim.poll() is None, "observe mode killed a foreign process"
        # explicit root kill: exactly that pid dies, exit 5
        sentinel2 = os.path.join(work, "ABORT2.root")
        r2 = subprocess.run(
            [sys.executable, GUARD, "--root", "root", "--once",
             "--budget-minutes", "45", "--watermark-ms", str(T0),
             "--sentinel", sentinel2,
             "--logs-dir", logs_dir, "--fixed-now", str(now), "--db", dbp,
             "--kill-root", "--root-pid", str(victim.pid)],
            capture_output=True, text=True, timeout=30)
        assert r2.returncode == 5, (r2.returncode, r2.stdout, r2.stderr)
        try:
            victim.wait(timeout=10)
        except subprocess.TimeoutExpired:
            victim.kill()
            raise AssertionError("--kill-root did not terminate the root pid")
    finally:
        if victim is not None and victim.poll() is None:
            try:
                os.killpg(os.getpgid(victim.pid), signal.SIGKILL)
            except OSError:
                pass
        shutil.rmtree(work, ignore_errors=True)


# --- AC10: read-only DB + write surfaces ------------------------------------

def test_read_only_db_uri():
    """AC10: the guard's DB connection is a file:…?mode=ro URI opened with
    uri=True; write surfaces are the sentinel and the one run-log record."""
    g = _load_guard()
    assert g.db_uri("/tmp/x/opencode.db") == "file:/tmp/x/opencode.db?mode=ro", \
        g.db_uri("/tmp/x/opencode.db")
    captured = {}

    class _FakeCon:
        def row_factory(self, *_):
            pass

    real = g.sqlite3.connect

    def _spy(url, **kw):
        captured["url"] = url
        captured["kw"] = kw
        return real(url, **kw)

    g.sqlite3.connect = _spy
    try:
        work = tempfile.mkdtemp(prefix="guard-ro-")
        dbp = os.path.join(work, "opencode.db")
        _make_db(dbp, [{"id": "root", "parent_id": None}])
        con = g.connect(dbp)
        con.close()
    finally:
        g.sqlite3.connect = real
        shutil.rmtree(work, ignore_errors=True)
    assert captured.get("kw", {}).get("uri") is True, captured
    assert str(captured.get("url", "")).endswith("?mode=ro"), captured


# --- coverage-gate expansion: dead-stream (registry row, no AC) -------------

def test_dead_stream_detection():
    """A dispatched child with zero messages and zero parts matches
    `dead-stream` (RM-026 class) — the registry row's detector."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-dead-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        ghost = {"id": "ghost1", "parent_id": "root", "title": "Review PR 99",
                 "agent": "reviewer", "time_created": T0, "time_updated": T0}
        s, m, p = _result_session("alive1", "root",
                                  text="## Findings\nok\n## Recommendation\nmerge")
        _make_db(dbp, [root, ghost] + s, m, p)
        hits = _scan(g, dbp, "root", contract="council-lens")
        dead = _hits(hits, "dead-stream")
        assert dead and dead[0]["sessions"] == ["ghost1"], (dead, _patterns(hits))
        assert "ghost1" not in {sid for h in _hits(hits, "empty-result")
                                for sid in h["sessions"]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- review-fix cases (review findings 1, 3, 4) ------------------------------

def test_kill_group_spares_no_lingering_member():
    """Finding 2 (discriminating): a leader that exited AND was reaped must
    not let a SIGTERM-ignoring group member survive the abort — group
    liveness is killpg(pgid, 0), never os.kill(leader, 0)."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-kg-")
    try:
        leaderf = os.path.join(work, "leader.pid")
        memberf = os.path.join(work, "member.pid")
        # setsid: the bash leader's pid is the process-group id. It spawns a
        # SIGTERM-ignoring python member, then exits (reaped below).
        subprocess.run(
            ["setsid", "bash", "-c",
             'echo $$ > "$1"; python3 -c '
             '"import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN);'
             ' time.sleep(30)" & echo $! > "$2"; exit 0',
             "bash", leaderf, memberf],
            timeout=10)
        for _ in range(50):
            if os.path.isfile(leaderf) and os.path.isfile(memberf):
                break
            time.sleep(0.05)
        assert os.path.isfile(leaderf) and os.path.isfile(memberf), \
            "leader/member pid handshake missing"
        leader = int(open(leaderf).read().strip())
        member = int(open(memberf).read().strip())
        # precondition: the leader is fully gone (the exact defect condition —
        # os.kill(leader, 0) raises while the group still has a live member)
        try:
            os.kill(leader, 0)
            leader_gone = False
        except OSError:
            leader_gone = True
        time.sleep(0.2)
        if not leader_gone:
            try:
                os.kill(leader, 0)
                raise AssertionError("leader never exited — fixture broken")
            except OSError:
                pass
        g.kill_group(leader, grace=1)
        time.sleep(0.2)
        assert _pid_dead(member), \
            f"TERM-ignoring group member {member} survived the group abort"
    finally:
        try:
            os.kill(int(open(memberf).read().strip()), signal.SIGKILL)
        except (OSError, FileNotFoundError, ValueError):
            pass
        shutil.rmtree(work, ignore_errors=True)


def test_unknown_contract_exits_4():
    """Finding 3: a typo'd --contract must not silently downgrade detection
    to emptiness-only — unknown contract is unclassifiable (exit 4)."""
    work = tempfile.mkdtemp(prefix="guard-uc-")
    try:
        dbp = os.path.join(work, "opencode.db")
        _make_db(dbp, [{"id": "root", "parent_id": None, "title": "orch"}])
        r = subprocess.run(
            [sys.executable, GUARD, "--root", "root", "--once",
             "--db", dbp, "--contract", "council-lense-typo"],
            capture_output=True, text=True, timeout=30)
        assert r.returncode == 4, (r.returncode, r.stdout, r.stderr)
        assert "unknown contract" in r.stderr, r.stderr
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_missing_root_exits_4():
    """Finding 4: an absent root session is unclassifiable (exit 4), never a
    clean pass over an empty node set."""
    work = tempfile.mkdtemp(prefix="guard-mr-")
    try:
        dbp = os.path.join(work, "opencode.db")
        _make_db(dbp, [{"id": "root", "parent_id": None, "title": "orch"}])
        r = subprocess.run(
            [sys.executable, GUARD, "--root", "ses_not_in_db", "--once",
             "--db", dbp],
            capture_output=True, text=True, timeout=30)
        assert r.returncode == 4, (r.returncode, r.stdout, r.stderr)
        assert "not found" in r.stderr, r.stderr
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_observe_watch_rescans():
    """Finding 1: observe mode honors --watch N (continuous supervision) and
    keeps scanning while the tree is warn-level — one scan per second."""
    work = tempfile.mkdtemp(prefix="guard-w-")
    proc = None
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s1, m1, p1 = _result_session("denied1", "root", text=None)
        p1.append({
            "id": "denied1-p2", "message_id": "denied1-m1",
            "session_id": "denied1", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "bash",
                     "state": {"status": "error",
                               "output": "permission requested: external_directory"
                                         " (/tmp/x); auto-rejecting"}}})
        _make_db(dbp, [root] + s1, m1, p1)
        proc = subprocess.Popen(
            [sys.executable, GUARD, "--root", "root", "--watch", "1",
             "--budget-minutes", "0",  # warn-only tree: no abort-class pattern
             "--watermark-ms", str(T0),
             "--db", dbp, "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(2.5)  # >= 2 scans at 1s cadence
        proc.terminate()
        out, _ = proc.communicate(timeout=5)
        scans = [l for l in out.splitlines() if l.strip().startswith("{")]
        assert len(scans) >= 2, \
            f"observe --watch ran {len(scans)} scan(s); expected continuous re-scan"
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
        shutil.rmtree(work, ignore_errors=True)


# --- child lifecycle (plan session-guard-task-child-lifecycle) ---------------

def _reasoning(sid, ms):
    """A reasoning part (no text, no tool) on the child's single assistant
    message — the still-streaming shape observed 2026-10-09."""
    return {"id": f"{sid}-r", "message_id": f"{sid}-m1", "session_id": sid,
            "time_created": ms, "time_updated": ms,
            "data": {"type": "reasoning", "text": "thinking about the task"}}


def test_in_flight_child_not_empty_result():
    """AC1: a still-streaming child (no text part yet, last event within the
    stall window, no in-flight tool) produces NO empty-result hit."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-inflight-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("stream1", "root", text=None)
        p.append(_reasoning("stream1", T0 + 600))
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 600) / 1000 + 10  # 10s after the last event: recent
        hits = _scan(g, dbp, "root", stall_seconds=240, call_seconds=300,
                     now=now)
        assert not _hits(hits, "empty-result"), _patterns(hits)
        assert not _hits(hits, "stalled"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_streaming_generation_not_stalled():
    """AC6 (RM-059): the guard inherits the change-clock gate — a child whose
    only movement is in-place part updates (creation 300 s old, time_updated
    5 s old) is neither `stalled` nor a false `empty-result`."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-streamgen-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        created, changed = T0 + 500, T0 + 295000
        sessions = [{"id": "streamgen1", "parent_id": "root",
                     "title": "Review PR 99", "agent": "reviewer",
                     "time_created": T0, "time_updated": changed}]
        messages = [{"id": "streamgen1-m1", "session_id": "streamgen1",
                     "role": "assistant", "time_created": created,
                     "time_updated": created}]
        parts = [
            {"id": "streamgen1-r", "message_id": "streamgen1-m1",
             "session_id": "streamgen1", "time_created": created,
             "time_updated": changed,
             "data": {"type": "reasoning", "text": "thinking"}},
            {"id": "streamgen1-t", "message_id": "streamgen1-m1",
             "session_id": "streamgen1", "time_created": created + 100,
             "time_updated": changed,
             "data": {"type": "text", "text": "partial answer so far"}},
        ]
        _make_db(dbp, [root] + sessions, messages, parts)
        now = (T0 + 300000) / 1000  # creation 299 s old, change 5 s old
        hits = _scan(g, dbp, "root", stall_seconds=240, call_seconds=300,
                     now=now)
        assert not _hits(hits, "stalled"), _patterns(hits)
        assert not _hits(hits, "empty-result"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_completed_child_not_stalled_or_empty():
    """AC2: a completed child (non-empty result text, no in-flight tool)
    quiet past the stall window produces NO stalled and NO empty-result hit."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-done-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("done1", "root", text="final answer")
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 600) / 1000 + 600  # 600s quiet > stall window (240)
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        assert not _hits(hits, "stalled"), _patterns(hits)
        assert not _hits(hits, "empty-result"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_dead_empty_child_still_empty_result():
    """AC3 (regression guard): an empty result, no in-flight call, quiet past
    the stall window still produces the empty-result hit (RM-023's shape)."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-deadempty-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("emptyq", "root", text=None)
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 600) / 1000 + 600
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        empty = _hits(hits, "empty-result")
        assert empty and "emptyq" in empty[0]["sessions"], _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_wave_failure_counts_only_real_failures():
    """AC4: a wave of 1 genuinely failed + 2 in-flight children produces NO
    wave-failure hit (1/3 < 0.6); in-flight children are not failures."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-wave2-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s1, m1, p1 = _result_session("fail0", "root", text=None, created=T0,
                                     title="Review A", agent="reviewer")
        s2, m2, p2 = _result_session("live1", "root", text=None,
                                     created=T0 + 1000, title="Review B",
                                     agent="reviewer")
        p2.append(_reasoning("live1", T0 + 1600))
        s3, m3, p3 = _result_session("live2", "root", text=None,
                                     created=T0 + 2000, title="Review C",
                                     agent="reviewer")
        p3.append(_reasoning("live2", T0 + 2600))
        _make_db(dbp, [root] + s1 + s2 + s3, m1 + m2 + m3, p1 + p2 + p3)
        now = (T0 + 2600) / 1000 + 10  # in-flight children are recent
        hits = _scan(g, dbp, "root", wave_ratio=0.6, stall_seconds=240,
                     now=now)
        assert not _hits(hits, "wave-failure"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_contract_mode_completed_and_in_flight():
    """AC6: with --contract, a completed child missing markers still fails
    validation (empty-result naming the missing markers); an in-flight child
    is skipped, never marked."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-contract-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s1, m1, p1 = _result_session("malformed1", "root", text="LGTM, all good.")
        s2, m2, p2 = _result_session("stream1", "root", text=None)
        p2.append(_reasoning("stream1", T0 + 600))
        _make_db(dbp, [root] + s1 + s2, m1 + m2, p1 + p2)
        now = (T0 + 600) / 1000 + 10
        hits = _scan(g, dbp, "root", contract="council-lens",
                     stall_seconds=240, now=now)
        empty = _hits(hits, "empty-result")
        named = {sid for h in empty for sid in h["sessions"]}
        assert named == {"malformed1"}, (named, _patterns(hits))
        ev = " ".join(str(h.get("evidence", "")) for h in empty)
        assert "Findings" in ev and "Recommendation" in ev, ev
        assert not _hits(hits, "stalled"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- permission-scan precision (plan revised 2026-10-09; AC9) ----------------

def test_permission_scan_ignores_successful_tool_output():
    """AC9(i): a child whose SUCCESSFUL (completed) tool output merely QUOTES
    denial-shaped text — reading the guard's own source / the supervision doc,
    the observed false positive on D1's session `ses_ede888d72ffe…` — produces
    NO permission-auto-reject hit, NO empty-result, and NO wave-failure. The
    scan reads denial carriers (error-state tool parts), not arbitrary output."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-perm-fp-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session(
            "reader1", "root",
            text="## Findings\nread the guard source\n## Recommendation\nmerge")
        # line-numbered source (a completed read's output) quoting the guard's
        # own PERMISSION_RE literals and the --allow-dirs hint, in the earlier
        # assistant message so the final message remains the completed turn.
        m.insert(0, {"id": "reader1-m0", "session_id": "reader1",
                     "role": "assistant", "time_created": T0 + 100,
                     "time_updated": T0 + 100})
        p.append({
            "id": "reader1-p2", "message_id": "reader1-m0",
            "session_id": "reader1", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "read",
                     "state": {"status": "completed", "output":
                               "80: PERMISSION_RE = re.compile(\n"
                               "81:     r\"permission requested: external_directory "
                               "\\(([^)]*)\\)[^.\\n]*auto-rejecting\"\n"
                               "82:     r\"|permission denied: \\S+ (\\S+)\")\n"
                               "285: f\"(hint: grant with --allow-dirs {path})\")"}}})
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 700) / 1000 + 600
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        assert not _hits(hits, "permission-auto-reject"), _patterns(hits)
        assert not _hits(hits, "empty-result"), _patterns(hits)
        assert not _hits(hits, "wave-failure"), _patterns(hits)
        assert not _hits(hits, "stalled"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_permission_scan_ignores_recovered_child():
    """AC9(ii): a REAL denial carrier (error-state tool part) followed by LATER
    events (the child survived and kept working to a result) produces NO
    permission hit; the child is judged by the normal streaming/done rules
    (here: done, not dead)."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-perm-rec-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("rec1", "root", text="recovered and finished")
        # the denial carrier: the exact AC3 shape (error-state tool part)
        p.append({
            "id": "rec1-p2", "message_id": "rec1-m1",
            "session_id": "rec1", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "bash",
                     "state": {"status": "error",
                               "output": "permission requested: external_directory"
                                         " (/tmp/audit-*); auto-rejecting"}}})
        # LATER event: the child kept working and completed
        p.append({
            "id": "rec1-p3", "message_id": "rec1-m1",
            "session_id": "rec1", "time_created": T0 + 800,
            "time_updated": T0 + 800,
            "data": {"type": "tool", "tool": "bash",
                     "state": {"status": "completed", "output": "ok"}}})
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 800) / 1000 + 600
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        assert not _hits(hits, "permission-auto-reject"), _patterns(hits)
        assert not _hits(hits, "empty-result"), _patterns(hits)
        assert not _hits(hits, "stalled"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- done predicate revision 2 (plan revised 2026-10-09 (2); AC11/AC12) ------

def test_streaming_text_only_child_not_done():
    """AC11(a): a still-streaming child whose last assistant message carries a
    non-empty text part but NO `step-finish` is NOT done. With recent events it
    is streaming: no result-level hit and no liveness hit. (The text alone is
    not a completed turn.)"""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-streamtext-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("streamtext1", "root",
                                  text="partial answer so far", terminal=False)
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 600) / 1000 + 10  # 10s after the last event: recent
        hits = _scan(g, dbp, "root", stall_seconds=240, call_seconds=300,
                     now=now)
        assert not _hits(hits, "empty-result"), _patterns(hits)
        assert not _hits(hits, "stalled"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_hung_interim_text_restored_stalled():
    """AC11(b), the restored true positive: a child with interim text, then
    trailing COMPLETED tool parts, NO `step-finish`, quiet past the stall
    window is NOT done and surfaces as `stalled` (the pre-fix `stuck1` shape:
    before the terminal-marker predicate it was marked done and went silent).
    Non-empty interim text is not an `empty-result` either."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-hungtext-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("hungtext1", "root",
                                  text="interim findings, still working",
                                  terminal=False)
        for off, cmd in ((2000, "pytest -q"), (3000, "pytest -q")):
            p.append({"id": f"hungtext1-t{off}", "message_id": "hungtext1-m1",
                      "session_id": "hungtext1", "time_created": T0 + off,
                      "time_updated": T0 + off,
                      "data": {"type": "tool", "tool": "bash",
                               "state": {"status": "completed",
                                         "input": {"command": cmd}}}})
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 3000) / 1000 + 700  # quiet past the open-step grace (600)
        hits = _scan(g, dbp, "root", stall_seconds=240, call_seconds=300,
                     now=now)
        patterns = _patterns(hits)
        assert "stalled" in patterns, patterns
        assert not _hits(hits, "empty-result"), patterns
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_live_v2_error_dict_denial_detected():
    """D4 live shape (2026-10-28): V2 2.1.4 puts the denial in
    `state.error = {type: permission.rejected, message: Permission denied:
    external_directory}` and the target in `state.input.path`. The guard must
    fire `permission-auto-reject` on that carrier, not only on the old
    `state.output` string fixture."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-live-denial-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("livedenial", "root", text=None)
        p.append({
            "id": "livedenial-t", "message_id": "livedenial-m1",
            "session_id": "livedenial", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "read",
                     "state": {"status": "error",
                               "input": {"path": "/etc/hostname"},
                               "error": {"type": "permission.rejected",
                                         "message": "Permission denied: "
                                                    "external_directory"}}}})
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 700) / 1000 + 600
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        patterns = _patterns(hits)
        assert "permission-auto-reject" in patterns, patterns
        hit = _hits(hits, "permission-auto-reject")[0]
        assert "/etc/hostname" in str(hit.get("evidence", "")), hit
        assert not _hits(hits, "empty-result"), patterns
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_denial_preceded_by_text_restored():
    """AC11(c), the restored true positive: a denial preceded by interim text
    in the same unfinished message (no `step-finish`) is NOT done, so the
    denial — the child's LATEST event — surfaces as `permission-auto-reject`.
    Before the terminal-marker predicate the text made the child `done` and
    the denial was suppressed."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-denialtext-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("denialtext1", "root",
                                  text="about to read the file", terminal=False)
        p.append({
            "id": "denialtext1-t", "message_id": "denialtext1-m1",
            "session_id": "denialtext1", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "bash",
                     "state": {"status": "error",
                               "output": "permission requested: external_directory"
                                         " (/tmp/audit-*); auto-rejecting"}}})
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 700) / 1000 + 600  # quiet past the stall window
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        patterns = _patterns(hits)
        assert "permission-auto-reject" in patterns, patterns
        assert not _hits(hits, "empty-result"), patterns
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_denial_latest_event_keyed_on_timestamp_not_index():
    """AC12 (denial recency): a denial carrier at the child's MAX time_created
    but NOT at the last part index (a timestamp tie with a later-sorting
    part) still fires `permission-auto-reject` — the recency check is on the
    event clock, not the part index. An index-keyed check downgrades this
    denial-death to `empty-result`."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-denialtie-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator"}
        s, m, p = _result_session("denialtie1", "root", text=None)
        # denial inserted first, a non-denial part at the SAME ms after it:
        # by index the denial is not last; by max(time_created) it is the
        # latest event (a tie must not downgrade it).
        p.append({
            "id": "denialtie1-t", "message_id": "denialtie1-m1",
            "session_id": "denialtie1", "time_created": T0 + 700,
            "time_updated": T0 + 700,
            "data": {"type": "tool", "tool": "bash",
                     "state": {"status": "error",
                               "output": "permission denied: external_directory"
                                         " /tmp/audit-report-*.txt"}}})
        p.append({"id": "denialtie1-s", "message_id": "denialtie1-m1",
                  "session_id": "denialtie1", "time_created": T0 + 700,
                  "time_updated": T0 + 700,
                  "data": {"type": "step-start"}})
        _make_db(dbp, [root] + s, m, p)
        now = (T0 + 700) / 1000 + 600  # quiet past the stall window
        hits = _scan(g, dbp, "root", stall_seconds=240, now=now)
        patterns = _patterns(hits)
        assert "permission-auto-reject" in patterns, patterns
        assert not _hits(hits, "empty-result"), patterns
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_control_interrupt_is_a_typed_call_without_kill_authority():
    """RM-069 AC9: the TUI's interrupt is the same typed call the guard
    exposes; kill authority stays guard-owned and explicit."""
    guard = _load_guard()
    td = tempfile.mkdtemp(prefix="guard-interrupt-")
    try:
        stub = os.path.join(td, "opencode")
        out = os.path.join(td, "argv.json")
        with open(stub, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "with open(os.environ['STUB_OUT'], 'a') as fh:\n"
                "    fh.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                "if os.environ.get('STUB_REFUSE'):\n"
                "    print('{\"_tag\": \"Conflict\"}')\n"
                "    print('HTTP 409 Conflict')\n"
                "    sys.exit(0)\n"
                "print('{\"interrupted\": true}')\n")
        os.chmod(stub, 0o755)
        env = {**os.environ, "OPENCODE_BIN": stub, "STUB_OUT": out,
               "OPENCODE_V2_NO_SERVICE": "1", "OPENCODE_V2_API_VIA_CLI": "1"}
        proc = subprocess.run([sys.executable, GUARD, "--interrupt", "ses_x"],
                              capture_output=True, text=True, env=env)
        assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
        assert "interrupt ses_x accepted" in proc.stdout, proc.stdout
        assert "killed" not in proc.stdout.lower(), proc.stdout
        calls = [json.loads(line) for line in open(out, encoding="utf-8")
                 if line.strip()]
        assert calls == [["api", "POST", "/api/session/ses_x/interrupt"]], calls

        refused = subprocess.run([sys.executable, GUARD, "--interrupt", "ses_x"],
                                 capture_output=True, text=True,
                                 env={**env, "STUB_REFUSE": "1"})
        assert refused.returncode == 2, (refused.returncode, refused.stdout)
        assert "refused" in refused.stdout, refused.stdout

        assert "same session" in guard.CONTROL["tui.interrupt"]
        assert "guard-only" in guard.CONTROL["guard.kill"]
    finally:
        shutil.rmtree(td, ignore_errors=True)


# --- RM-054: per-wave watermark scope, budget origin, CLI default -------------

def _wave_session(prefix, idx, parent, created, failed):
    text = None if failed else "## Findings\nok\n## Recommendation\nmerge"
    return _result_session(f"{prefix}{idx}", parent, text=text,
                           created=created, title=f"Review PR {idx}",
                           agent="reviewer")


def test_watermark_ignores_historical_wave_failure():
    """AC1 (RM-054): a historical 3/5-empty wave before the watermark is out
    of scope — no old-child hit, no historical wave-failure, no root-age
    budget-exceeded — while a later healthy wave is supervised cleanly."""
    g = _load_guard()
    params = inspect.signature(g.detect_patterns).parameters
    assert "watermark_ms" in params, \
        "detect_patterns missing watermark_ms (RM-054) — no per-wave scope"
    work = tempfile.mkdtemp(prefix="guard-wm-hist-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        sessions, messages, parts = [], [], []
        old_ids = set()
        for i in range(5):
            s, m, p = _wave_session("old", i, "root", T0 + i * 2000, i < 3)
            sessions += s
            messages += m
            parts += p
            old_ids.add(f"old{i}")
        watermark = T0 + 60 * 60 * 1000  # 60 min after the ancient root
        for i in range(2):
            s, m, p = _wave_session(
                "new", i, "root", watermark + 60_000 + i * 1000, False)
            sessions += s
            messages += m
            parts += p
        _make_db(dbp, [root] + sessions, messages, parts)
        now = (watermark + 120_000) / 1000
        hits = _scan(g, dbp, "root", contract="council-lens", wave_ratio=0.6,
                     watermark_ms=watermark, now=now)
        assert not _hits(hits, "wave-failure"), _patterns(hits)
        assert not _hits(hits, "budget-exceeded"), _patterns(hits)
        for h in hits:
            assert old_ids.isdisjoint(h["sessions"]), h
            assert not any(oid in str(h.get("evidence", ""))
                           for oid in old_ids), h
        assert hits == [], _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_watermark_retains_current_wave_failure():
    """AC2 (RM-054): the watermark is inclusive — a new 3/5-empty wave whose
    first child has time_created == watermark_ms fires exactly one
    wave-failure naming only new children; no old child appears in any hit."""
    g = _load_guard()
    params = inspect.signature(g.detect_patterns).parameters
    assert "watermark_ms" in params, \
        "detect_patterns missing watermark_ms (RM-054) — no per-wave scope"
    work = tempfile.mkdtemp(prefix="guard-wm-cur-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        sessions, messages, parts = [], [], []
        old_ids = set()
        for i in range(5):
            s, m, p = _wave_session("old", i, "root", T0 + i * 2000, i < 3)
            sessions += s
            messages += m
            parts += p
            old_ids.add(f"old{i}")
        watermark = T0 + 60 * 60 * 1000
        new_failed = set()
        for i in range(5):
            failed = i < 3
            s, m, p = _wave_session(
                "new", i, "root", watermark + i * 1000, failed)
            sessions += s
            messages += m
            parts += p
            if failed:
                new_failed.add(f"new{i}")
        _make_db(dbp, [root] + sessions, messages, parts)
        now = (watermark + 5000) / 1000 + 600
        hits = _scan(g, dbp, "root", contract="council-lens", wave_ratio=0.6,
                     watermark_ms=watermark, now=now)
        waves = _hits(hits, "wave-failure")
        assert len(waves) == 1, (len(waves), _patterns(hits))
        assert waves[0]["action"] == "abort", waves[0]
        assert set(waves[0]["sessions"]) == new_failed, waves[0]
        for h in hits:
            assert old_ids.isdisjoint(h["sessions"]), h
            assert not any(oid in str(h.get("evidence", ""))
                           for oid in old_ids), h
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_long_lived_root_uses_wave_budget():
    """AC4 (RM-054): the budget origin is watermark_ms — an ancient root
    (7,388 min old at the watermark) with a 10-min supervised window is clean,
    a 46-min window yields one abort-class budget-exceeded whose evidence says
    `supervised window 46min`, and --budget-minutes 0 disables the hit."""
    g = _load_guard()
    params = inspect.signature(g.detect_patterns).parameters
    assert "watermark_ms" in params, \
        "detect_patterns missing watermark_ms (RM-054) — no wave budget origin"
    work = tempfile.mkdtemp(prefix="guard-wm-budget-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        _make_db(dbp, [root])
        watermark = T0 + 7388 * 60 * 1000
        clean_now = (watermark + 10 * 60 * 1000) / 1000
        clean = _scan(g, dbp, "root", budget_minutes=45,
                      watermark_ms=watermark, now=clean_now)
        assert not _hits(clean, "budget-exceeded"), _patterns(clean)
        over_now = (watermark + 46 * 60 * 1000) / 1000
        over = _scan(g, dbp, "root", budget_minutes=45,
                     watermark_ms=watermark, now=over_now)
        budget = _hits(over, "budget-exceeded")
        assert len(budget) == 1, _patterns(over)
        assert budget[0]["action"] == "abort", budget[0]
        assert "supervised window 46min" in budget[0]["evidence"], budget[0]
        off = _scan(g, dbp, "root", budget_minutes=0,
                    watermark_ms=watermark, now=over_now)
        assert not _hits(off, "budget-exceeded"), _patterns(off)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_default_watermark_is_reported_and_scopes_cli():
    """AC3 (RM-054): production CLI default resolves one watermark at startup
    (--fixed-now seam), reports it as top-level integer watermark_ms in --json,
    and scopes nodes to root plus descendants created at/after it; with a
    historical failed wave and a healthy child at fixed-now it exits 0 with
    hits == []. Pre-fix it fails on the return code (historical abort)."""
    work = tempfile.mkdtemp(prefix="guard-wm-cli-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        sessions, messages, parts = [], [], []
        for i in range(5):
            s, m, p = _wave_session("old", i, "root", T0 + i * 2000, i < 3)
            sessions += s
            messages += m
            parts += p
        fixed_now = T0 / 1000 + 60 * 60  # 60 min after the ancient root
        watermark_ms = int(fixed_now * 1000)
        s, m, p = _result_session(
            "health1", "root",
            text="## Findings\nok\n## Recommendation\nmerge",
            created=watermark_ms, title="Healthy wave child", agent="reviewer")
        sessions += s
        messages += m
        parts += p
        _make_db(dbp, [root] + sessions, messages, parts)
        sentinel = os.path.join(work, "ABORT.root")
        logs_dir = os.path.join(work, "logs")
        os.makedirs(logs_dir)
        r = subprocess.run(
            [sys.executable, GUARD, "--root", "root", "--once",
             "--budget-minutes", "45", "--sentinel", sentinel,
             "--logs-dir", logs_dir, "--json",
             "--fixed-now", str(fixed_now), "--db", dbp],
            capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
        scans = [json.loads(l) for l in r.stdout.splitlines()
                 if l.strip().startswith("{")]
        assert scans, r.stdout
        scan = scans[-1]
        assert scan["hits"] == [], scan["hits"]
        assert scan["watermark_ms"] == watermark_ms, scan
        assert {n["id"] for n in scan["nodes"]} == {"root", "health1"}, \
            {n["id"] for n in scan["nodes"]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --- RM-054 re-plan: current V2 2.4.2 normalized storage rows -----------------

def test_session_part_guard_patterns_live_shape():
    """AC4: guard result/permission/lifecycle classification consumes
    normalized session_part rows — an unfinished child denied latest yields
    permission-auto-reject with the path and no shadow empty-result, a quiet
    empty child still yields empty-result, and a quiet completed read+text
    child yields neither empty-result nor stalled."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-norm-patterns-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        sessions = [
            {"id": "denied1", "parent_id": "root", "title": "denied review",
             "agent": "reviewer", "time_created": T0 + 790_000,
             "time_updated": T0 + 790_000},
            {"id": "empty1", "parent_id": "root", "title": "empty review",
             "agent": "reviewer", "time_created": T0,
             "time_updated": T0 + 600},
            {"id": "done1", "parent_id": "root", "title": "done review",
             "agent": "reviewer", "time_created": T0 + 120_000,
             "time_updated": T0 + 120_600},
        ]
        messages = [
            {"id": "denied1-m1", "session_id": "denied1", "role": "assistant",
             "seq": 1, "time_created": T0 + 790_000,
             "time_updated": T0 + 790_000},
            {"id": "empty1-m1", "session_id": "empty1", "role": "assistant",
             "seq": 1, "time_created": T0 + 100, "time_updated": T0 + 600},
            {"id": "done1-m1", "session_id": "done1", "role": "assistant",
             "seq": 1, "time_created": T0 + 120_100,
             "time_updated": T0 + 120_600, "finish": "stop"},
        ]
        denial_state = {
            "status": "error",
            "input": {"path": "/etc/secret"},
            "error": {"type": "permission",
                      "message": "permission requested: external_directory"
                                 " (/etc/secret); auto-rejecting"},
        }
        parts = [
            {"message_id": "denied1-m1", "session_id": "denied1",
             "ordinal": 0, "time_created": T0 + 790_100,
             "time_updated": T0 + 790_100,
             "data": {"type": "reasoning", "text": "about to read"}},
            {"message_id": "denied1-m1", "session_id": "denied1",
             "ordinal": 1, "time_created": T0 + 790_200,
             "time_updated": T0 + 790_200,
             "data": {"type": "tool", "name": "read",
                      "state": denial_state}},
            {"message_id": "empty1-m1", "session_id": "empty1",
             "ordinal": 0, "time_created": T0 + 500,
             "time_updated": T0 + 600,
             "data": {"type": "reasoning", "text": "still thinking"}},
            {"message_id": "done1-m1", "session_id": "done1",
             "ordinal": 0, "time_created": T0 + 120_200,
             "time_updated": T0 + 120_300, "call_id": "call_read",
             "data": {"type": "tool", "name": "read",
                      "state": {"status": "completed",
                                "input": {"path":
                                          "/repo/docs/roadmap-detail/RM-054.md"}}}},
            {"message_id": "done1-m1", "session_id": "done1",
             "ordinal": 1, "time_created": T0 + 120_400,
             "time_updated": T0 + 120_500,
             "data": {"type": "text", "text": "final answer"}},
        ]
        _make_normalized_db(dbp, [root] + sessions, messages, parts)
        con = g.connect(dbp)
        try:
            lib = {
                sid: [d.get("type")
                      for _ms, d in g._load_parts(con, sid)]
                for sid in ("denied1", "empty1", "done1")
            }
        finally:
            con.close()
        assert "tool" in lib["denied1"], \
            f"denied1 normalized tool row not exposed: {lib['denied1']}"
        assert "reasoning" in lib["empty1"], \
            f"empty1 normalized reasoning row not exposed: {lib['empty1']}"
        assert {"tool", "text"} <= set(lib["done1"]), \
            f"done1 normalized tool/text rows not exposed: {lib['done1']}"
        now = T0 / 1000 + 800  # denied ~10s recent; empty/done quiet; root <45m
        hits = _scan(g, dbp, "root", stall_seconds=240, call_seconds=300,
                     now=now)
        perm = _hits(hits, "permission-auto-reject")
        assert any("denied1" in h["sessions"] for h in perm), _patterns(hits)
        assert any("/etc/secret" in str(h.get("evidence", "")) for h in perm), perm
        empty = _hits(hits, "empty-result")
        empty_ids = {sid for h in empty for sid in h["sessions"]}
        assert "empty1" in empty_ids, _patterns(hits)
        assert "denied1" not in empty_ids, empty
        assert "done1" not in empty_ids, empty
        stalled_ids = {sid for h in _hits(hits, "stalled")
                       for sid in h["sessions"]}
        assert "done1" not in stalled_ids, _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_session_part_guard_wave_live_shape():
    """AC4/AC6: a normalized old 3/5-empty wave before the watermark is
    excluded while a new 3/5-empty wave beginning exactly at the inclusive
    watermark yields one wave-failure naming only its three failed children;
    the ancient root yields no root-age budget hit inside the 45-minute
    supervised window."""
    g = _load_guard()
    work = tempfile.mkdtemp(prefix="guard-norm-wave-")
    try:
        dbp = os.path.join(work, "opencode.db")
        root = {"id": "root", "parent_id": None, "title": "orchestrator",
                "time_created": T0, "time_updated": T0}
        sessions, messages, parts = [], [], []

        def add_wave(prefix, base):
            for i in range(5):
                sid = f"{prefix}{i}"
                created = base + i * 1000
                failed = i < 3
                sessions.append({
                    "id": sid, "parent_id": "root",
                    "title": f"Review PR {prefix}{i}", "agent": "reviewer",
                    "time_created": created, "time_updated": created + 900})
                messages.append({
                    "id": f"{sid}-m1", "session_id": sid,
                    "role": "assistant", "seq": 1,
                    "time_created": created + 200,
                    "time_updated": created + 900,
                    "finish": None if failed else "stop"})
                if failed:
                    parts.append({
                        "message_id": f"{sid}-m1", "session_id": sid,
                        "ordinal": 0, "time_created": created + 300,
                        "time_updated": created + 300,
                        "data": {"type": "tool", "name": "read",
                                 "state": {"status": "completed",
                                           "input": {"path": "/repo/x"}}}})
                else:
                    parts.append({
                        "message_id": f"{sid}-m1", "session_id": sid,
                        "ordinal": 0, "time_created": created + 300,
                        "time_updated": created + 300,
                        "data": {"type": "text",
                                 "text": "## Findings\nok\n"
                                         "## Recommendation\nmerge"}})

        add_wave("old", T0)
        watermark = T0 + 60 * 60 * 1000
        add_wave("new", watermark)
        _make_normalized_db(dbp, [root] + sessions, messages, parts)
        con = g.connect(dbp)
        try:
            new0_types = [d.get("type")
                          for _ms, d in g._load_parts(con, "new0")]
            new3_types = [d.get("type")
                          for _ms, d in g._load_parts(con, "new3")]
        finally:
            con.close()
        assert "tool" in new0_types, \
            f"normalized failed-child tool row not exposed: {new0_types}"
        assert "text" in new3_types, \
            f"normalized healthy-child text row not exposed: {new3_types}"
        now = (watermark + 5000) / 1000 + 600
        hits = _scan(g, dbp, "root", contract="council-lens", wave_ratio=0.6,
                     watermark_ms=watermark, now=now)
        waves = _hits(hits, "wave-failure")
        assert len(waves) == 1, (len(waves), _patterns(hits))
        assert waves[0]["action"] == "abort", waves[0]
        assert set(waves[0]["sessions"]) == {"new0", "new1", "new2"}, waves[0]
        old_ids = {f"old{i}" for i in range(5)}
        for hit in hits:
            assert old_ids.isdisjoint(hit["sessions"]), hit
        assert not _hits(hits, "budget-exceeded"), _patterns(hits)
    finally:
        shutil.rmtree(work, ignore_errors=True)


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
    print(f"{len(tests) - failed}/{len(tests)} cases passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
