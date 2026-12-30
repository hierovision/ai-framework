#!/usr/bin/env python3
"""Read-only reconciliation sweep for detached run-vehicle dispatches (RM-062).

After an orchestrator or host restart, a detached dispatch can be orphaned:
its files persist but nothing re-drives it. This sweep reads the existing
durable surface (heartbeat, recovery record, dispatch log, session file, run
log, worktree, `/proc`, and the read-only session store) and classifies each
unclaimed, detached dispatch whose process is gone:

  * `completed-but-unlanded` — successful terminal evidence plus a non-empty
    result (file or session text) and no proof of landing; action `land`
  * `interrupted` — any other candidate with a child session id; action
    `resume`
  * `dead` — any other candidate without a child session id; action `inspect`

It only reads and reports. It never imports `dispatch_agent`, writes the
session DB, delivers a wake, kills a process, lands a worktree, or resumes a
session. Every DB read goes through the shared adapter's `file:...?mode=ro`
URI. Recovery records written by `dispatch_agent.py --detach-child` use
schema v1 and are written atomically (this module also owns the write helper
used by the dispatcher).

Exit codes: 0 a report was produced (including findings or per-input
degradation); 2 usage error; 4 no report could be produced.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import observe_completion  # noqa: E402 - current-attempt scope owner
import opencode_v2 as v2  # noqa: E402 - read-only session adapter
import watch_agent  # noqa: E402 - heartbeat + terminal predicate owner

DEFAULT_DELEGATION_DIR = os.path.join(".scratch", "delegation")
DEFAULT_LOGS_DIR = "logs"
DEFAULT_INTERVAL = observe_completion.DEFAULT_INTERVAL
DEFAULT_DEADLINE = observe_completion.DEFAULT_DEADLINE
WAKE_GRACE_SECONDS = DEFAULT_INTERVAL + DEFAULT_DEADLINE
TERMINAL_IDLE_OUTCOMES = {
    "succeeded", "success", "failed", "error", "interrupted", "stopped",
}
SUCCESS_IDLE_OUTCOMES = {"succeeded", "success"}
TERMINAL_HB_TAGS = ("DONE", "BLOCKED")
_UNSET = object()


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


# --- recovery-record contract (write helper lives here; read is tolerant) ----

def write_recovery_record(path, record):
    """Atomically replace `<heartbeat>.recovery.json` (schema v1)."""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
        fh.write("\n")
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    os.replace(tmp, path)


def load_recovery_record(path):
    """Return `(record, error)`. A malformed record is an explicit error."""
    if not path or not os.path.isfile(path):
        return None, None
    try:
        with open(path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError):
        return None, "malformed-recovery"
    if not isinstance(record, dict):
        return None, "malformed-recovery"
    if record.get("schema_version") != 1:
        return None, "malformed-recovery"
    for key in ("run_id", "heartbeat", "agent"):
        if not record.get(key):
            return None, "malformed-recovery"
    return record, None


def read_recovery_record(path):
    """The parsed recovery record, or None (convenience for callers)."""
    return load_recovery_record(path)[0]


# --- process helpers ---------------------------------------------------------

def _parse_stat(text):
    """(state, start_ticks) from `/proc/<pid>/stat` text, tolerating comm."""
    try:
        rest = text.rsplit(")", 1)[1].split()
    except (IndexError, AttributeError):
        return None, None
    state = rest[0] if rest else None
    ticks = None
    if len(rest) >= 20:
        try:
            ticks = int(rest[19])
        except (TypeError, ValueError):
            ticks = None
    return state, ticks


def proc_start_ticks(pid):
    """The `/proc/<pid>/stat` start tick, or None when unreadable."""
    if not pid:
        return None
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8",
                  errors="replace") as fh:
            _state, ticks = _parse_stat(fh.read())
    except (OSError, ValueError):
        return None
    return ticks


def process_identity(pid):
    """Nullable PID/start-tick pair for a live process id."""
    if not pid:
        return None
    return {"pid": int(pid), "start_ticks": proc_start_ticks(pid)}


def read_proc_table():
    """A read-only `/proc` snapshot, or None when `/proc` is unavailable."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    table = {}
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8",
                      errors="replace") as fh:
                state, ticks = _parse_stat(fh.read())
        except FileNotFoundError:
            continue
        except OSError:
            state, ticks = None, None
        argv = None
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                raw = fh.read()
            argv = [p.decode("utf-8", errors="replace")
                    for p in raw.split(b"\x00") if p]
        except FileNotFoundError:
            continue
        except OSError:
            argv = None
        table[pid] = {"state": state, "start_ticks": ticks, "argv": argv}
    return table


def pair_state(pair, proc_table):
    """live / gone / unknown for a recorded PID/start-tick pair."""
    if not isinstance(pair, dict):
        return "unknown"
    pid = pair.get("pid")
    recorded = pair.get("start_ticks")
    if not isinstance(pid, int) or pid <= 0 or recorded is None:
        return "unknown"
    if proc_table is None:
        return "unknown"
    entry = proc_table.get(pid)
    if entry is None:
        return "gone"
    if entry.get("state") == "Z":
        return "gone"
    ticks = entry.get("start_ticks")
    if ticks is None:
        return "unknown"
    try:
        if int(ticks) != int(recorded):
            return "gone"
    except (TypeError, ValueError):
        return "unknown"
    return "live"


def _same_path(candidate, target):
    try:
        return (os.path.abspath(candidate) == os.path.abspath(target)
                or os.path.realpath(candidate) == os.path.realpath(target))
    except (OSError, ValueError):
        return False


def _argv_mentions_heartbeat(argv, hb_path):
    target = os.path.abspath(hb_path)
    for i, token in enumerate(argv):
        if token == target:
            return True
        if token == "--heartbeat" and i + 1 < len(argv):
            if _same_path(argv[i + 1], target):
                return True
    return False


def observer_state(hb_path, proc_table):
    """live / gone / unknown for the completion-observer of a heartbeat."""
    if proc_table is None:
        return "unknown"
    my_pid = os.getpid()
    found = False
    unreadable = False
    for pid, entry in proc_table.items():
        if pid == my_pid:
            continue
        argv = entry.get("argv")
        if argv is None:
            unreadable = True
            continue
        if not any("observe_completion.py" in token for token in argv):
            continue
        if _argv_mentions_heartbeat(argv, hb_path):
            found = True
            break
    if found:
        return "live"
    if unreadable:
        return "unknown"
    return "gone"


def legacy_process_state(hb_path, child_session, proc_table):
    """live / gone / unknown for a legacy (record-less) dispatch candidate."""
    if proc_table is None:
        return "unknown"
    my_pid = os.getpid()
    found = False
    unreadable = False
    for pid, entry in proc_table.items():
        if pid == my_pid:
            continue
        argv = entry.get("argv")
        if argv is None:
            unreadable = True
            continue
        if not argv:
            continue
        if any("observe_completion.py" in token for token in argv):
            continue
        if any("reconcile_dispatches.py" in token for token in argv):
            continue
        if _argv_mentions_heartbeat(argv, hb_path):
            found = True
            break
        if child_session:
            for i, token in enumerate(argv):
                if (token == "--session" and i + 1 < len(argv)
                        and argv[i + 1] == child_session):
                    found = True
                    break
        if found:
            break
    if found:
        return "live"
    if unreadable:
        return "unknown"
    return "gone"


# --- discovery + identity resolution ----------------------------------------

def discover_heartbeats(delegation_dir, explicit):
    """Default discovery: `.progress` files with a detached sibling artifact."""
    found = []
    seen = set()
    for hb in explicit or []:
        path = os.path.abspath(hb)
        if path not in seen:
            found.append(path)
            seen.add(path)
    if delegation_dir and os.path.isdir(delegation_dir):
        try:
            names = sorted(os.listdir(delegation_dir))
        except OSError:
            names = []
        for name in names:
            if not name.endswith(".progress"):
                continue
            hb = os.path.abspath(os.path.join(delegation_dir, name))
            if (os.path.isfile(hb + ".dispatch.log")
                    or os.path.isfile(hb + ".recovery.json")):
                if hb not in seen:
                    found.append(hb)
                    seen.add(hb)
    return found


def _parse_command_options(command):
    try:
        tokens = shlex.split(command)
    except (TypeError, ValueError):
        tokens = str(command or "").split()
    opts = {}
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token in ("--heartbeat", "--wake-to", "--wake-agent",
                     "--delegation-to", "--worktree", "--prompt-file",
                     "--dir", "--server"):
            if i + 1 < len(tokens):
                opts[token] = tokens[i + 1]
                i += 2
                continue
        elif token in ("--standalone", "--detach"):
            opts[token] = True
        i += 1
    return opts


def gate_metadata(hb_path, delegation_dir):
    """Detached/wake/worktree flags from the gate record when available."""
    meta = {
        "agent": None, "wake_to": None, "wake_agent": None,
        "worktree": None, "branch": None, "detached": False,
        "server_mode": None, "prompt_file": None, "found": False,
    }
    records = []
    base = (hb_path[:-len(".progress")]
            if hb_path.endswith(".progress") else hb_path)
    for candidate in (base + ".json", hb_path + ".json"):
        if os.path.isfile(candidate):
            records.append(candidate)
    if delegation_dir and os.path.isdir(delegation_dir):
        try:
            for name in sorted(os.listdir(delegation_dir)):
                if name.endswith(".json"):
                    path = os.path.join(delegation_dir, name)
                    if path not in records:
                        records.append(path)
        except OSError:
            pass
    selected = None
    for path in records:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        opts = _parse_command_options(data.get("command"))
        hb_value = (opts.get("--heartbeat") or data.get("heartbeat"))
        if hb_value and _same_path(hb_value, hb_path):
            selected = (data, opts)
            break
        if path in (base + ".json", hb_path + ".json") and not hb_value:
            selected = (data, opts)
            break
    if selected is None:
        return meta
    data, opts = selected
    meta["found"] = True
    meta["agent"] = data.get("agent")
    meta["wake_to"] = data.get("wake_to") or opts.get("--wake-to")
    meta["wake_agent"] = data.get("wake_agent") or opts.get("--wake-agent")
    meta["worktree"] = data.get("worktree") or opts.get("--worktree")
    meta["branch"] = data.get("branch")
    meta["detached"] = bool(data.get("detached") or opts.get("--detach"))
    meta["prompt_file"] = data.get("prompt_file") or opts.get("--prompt-file")
    if data.get("server_mode") in ("standalone", "shared"):
        meta["server_mode"] = data["server_mode"]
    elif opts.get("--server") or (
            (opts.get("--delegation-to") or opts.get("--wake-to"))
            and not opts.get("--standalone")):
        meta["server_mode"] = "shared"
    elif opts.get("--standalone") or meta["found"]:
        meta["server_mode"] = "standalone"
    return meta


def parse_dispatch_log(path):
    info = {"agent": None, "session_id": None, "result": None,
            "run_log": None, "worktree": None, "branch": None}
    if not path or not os.path.isfile(path):
        return info
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return info
    for line in lines:
        text = line.strip()
        match = re.match(r"dispatch:\s+agent=(\S+)", text)
        if match:
            info["agent"] = match.group(1)
            continue
        match = re.match(r"session_id=(\S+)", text)
        if match:
            info["session_id"] = match.group(1)
            continue
        match = re.match(r"result=(.+)", text)
        if match:
            info["result"] = match.group(1).strip()
            continue
        match = re.match(r"run_log=(.+)", text)
        if match:
            info["run_log"] = match.group(1).strip()
            continue
        match = re.match(r"worktree=(\S+)\s+branch=(\S+)", text)
        if match:
            info["worktree"] = match.group(1)
            info["branch"] = match.group(2)
    return info


def read_session_file(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    match = re.search(r"session_id=(\S+)", text)
    return match.group(1) if match else None


def heartbeat_header_agent(hb_path):
    if not hb_path or not os.path.isfile(hb_path):
        return None
    try:
        with open(hb_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("# progress:"):
                    match = re.match(r"# progress:\s*(\S+)\s+dispatch\b",
                                     line.strip())
                    return match.group(1) if match else None
                if line.strip() and not line.startswith("#"):
                    break
    except OSError:
        return None
    return None


# --- terminal / wake / session evidence --------------------------------------

def terminal_entry(hb):
    for entry in observe_completion.current_entries(hb):
        if len(entry) >= 3 and entry[1] in TERMINAL_HB_TAGS:
            return entry
    return None


def wake_entry(hb):
    selected = None
    for ts, tag, rest in observe_completion.current_entries(hb):
        if tag in ("WAKE", "WAKE_DEFERRED"):
            selected = (ts, tag, rest)
    return selected


def parse_wake(entry):
    if not entry:
        return {"kind": None, "outcome": None, "reason": None}
    _ts, tag, rest = entry
    reason_match = re.search(r"reason=(\S+)", rest or "")
    parts = (rest or "").split()
    return {
        "kind": tag,
        "outcome": parts[0] if parts else None,
        "reason": reason_match.group(1) if reason_match else None,
    }


def open_session_db(path):
    """Open the session store read-only through the shared adapter."""
    if not path or not os.path.isfile(path):
        return None
    return v2.connect(path)


def session_evidence(con, child_session):
    empty = {"row_found": False, "idle_outcome": None,
             "terminal_result": False, "result_text": ""}
    if con is None or not child_session:
        return empty
    try:
        sess = v2.find_session(con, sid=child_session)
        if sess is None:
            return empty
        _idle, outcome = v2.idle_state(sess)
        parts = v2.load_parts(con, sess["id"])
        terminal = False
        if parts:
            analysis = watch_agent.analyze_session(
                sess, parts, watch_agent.DEFAULT_CALL_SECONDS,
                watch_agent.DEFAULT_LOOP_REPEATS)
            terminal = bool(watch_agent.has_terminal_result(
                parts, analysis["running"]))
        text = v2.result_text(con, child_session) or ""
        return {"row_found": True, "idle_outcome": outcome,
                "terminal_result": terminal, "result_text": text}
    except Exception:  # noqa: BLE001 - a broken DB read is unknown evidence
        return empty


# --- run-log correlation -----------------------------------------------------

def _read_run_log_records(logs_dir):
    if not logs_dir or not os.path.isdir(logs_dir):
        return []
    out = []
    try:
        names = sorted(os.listdir(logs_dir))
    except OSError:
        return []
    for name in names:
        if not (name.startswith("run-") and name.endswith(".jsonl")):
            continue
        path = os.path.join(logs_dir, name)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("kind") == "agent":
                out.append((path, record))
    return out


def match_run_log(logs_dir, agent, run_id, terminal_ts, legacy):
    """Return `(path, match_kind, record)`; match_kind names ambiguity."""
    records = _read_run_log_records(logs_dir)
    if legacy:
        if not agent or not terminal_ts:
            return None, "none", None
        matches = [(path, rec) for path, rec in records
                   if rec.get("agent") == agent
                   and rec.get("ts") == terminal_ts]
        if not matches:
            return None, "none", None
        if len(matches) > 1:
            return None, "ambiguous", None
        path, rec = matches[0]
        return path, "exact-second", rec
    if not run_id:
        return None, "none", None
    matches = [(path, rec) for path, rec in records
               if rec.get("run_id") == run_id]
    if not matches:
        return None, "none", None
    if len(matches) > 1:
        return None, "ambiguous", None
    path, rec = matches[0]
    if rec.get("agent") != agent:
        return None, "conflict", rec
    return path, "run-id", rec


# --- worktree landing (read-only git) ---------------------------------------

def _git_read(repo, args):
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        return subprocess.run(["git", "-C", repo] + args,
                              capture_output=True, text=True, timeout=10,
                              env=env)
    except (OSError, subprocess.SubprocessError):
        return None


def worktree_landing(worktree, branch):
    """landed / unlanded / unknown / not-configured (read-only probes)."""
    if not worktree and not branch:
        return "not-configured"
    if not worktree or not branch:
        return "unknown"
    path = os.path.abspath(worktree)
    if not os.path.isdir(path):
        return "unknown"
    status = _git_read(path, ["status", "--porcelain"])
    if status is None or status.returncode != 0:
        return "unknown"
    if (status.stdout or "").strip():
        return "unlanded"
    ref = f"refs/heads/{branch}"
    verify = _git_read(path, ["rev-parse", "--verify", "--quiet", ref])
    if verify is None or verify.returncode != 0:
        return "unknown"
    ancestor = _git_read(path, ["merge-base", "--is-ancestor", ref, "main"])
    if ancestor is None:
        return "unknown"
    if ancestor.returncode == 0:
        return "landed"
    if ancestor.returncode == 1:
        return "unlanded"
    return "unknown"


# --- classification ----------------------------------------------------------

def _parse_ts(ts):
    return observe_completion._parse_ts(ts)


def _result_file_state(path):
    if not path:
        return False, False
    try:
        if not os.path.isfile(path):
            return False, False
        with open(path, encoding="utf-8", errors="replace") as fh:
            return True, bool(fh.read().strip())
    except OSError:
        return True, False


def _classify_candidate(hb_path, hb, ctx):
    """Return ("finding", item) or ("skipped", item). Updates ctx degraded."""
    delegation_dir = ctx["delegation_dir"]
    logs_dir_default = ctx["logs_dir"]
    proc_table = ctx["proc_table"]
    now_epoch = ctx["now_epoch"]
    con = ctx["con"]
    recovery_path = hb_path + ".recovery.json"
    dispatch_log_path = hb_path + ".dispatch.log"
    session_file_path = hb_path + ".session"

    recovery, rec_error = load_recovery_record(recovery_path)
    gate = gate_metadata(hb_path, delegation_dir)
    dispatch = parse_dispatch_log(dispatch_log_path)
    session_file_child = read_session_file(session_file_path)
    detached = (recovery is not None
                or os.path.isfile(recovery_path)
                or os.path.isfile(dispatch_log_path)
                or gate["detached"])
    if not detached:
        return "skipped", {"reason": "not-detached", "agent": gate["agent"],
                           "child_session": session_file_child}

    if rec_error:
        ctx["degraded"] = True
        return "skipped", {"reason": rec_error, "agent": gate["agent"],
                           "child_session": session_file_child}

    if recovery is not None:
        mode = "recovery"
        agent = recovery.get("agent")
        run_id = recovery.get("run_id")
        child_session = recovery.get("child_session")
        result_path = recovery.get("result")
        logs_dir = recovery.get("logs_dir") or logs_dir_default
        worktree = recovery.get("worktree")
        branch = recovery.get("branch")
        wake_to = recovery.get("wake_to")
        wake_agent = recovery.get("wake_agent")
        server_mode = recovery.get("server_mode") or "standalone"
        dispatcher_pair = recovery.get("dispatcher")
        opencode_pair = recovery.get("opencode")
        prompt_file = recovery.get("prompt_file")
        if not result_path and prompt_file:
            result_path = prompt_file + ".result.md"
    else:
        mode = "legacy"
        agent = (dispatch["agent"] or gate["agent"]
                 or heartbeat_header_agent(hb_path))
        run_id = None
        child_session = dispatch["session_id"] or session_file_child
        prompt_file = None
        start_entry = next((e for e in observe_completion.current_entries(hb)
                            if e[1] == "START"), None)
        if start_entry is not None:
            prompt_file = start_entry[2] or None
        if not prompt_file:
            prompt_file = gate["prompt_file"]
        result_path = dispatch["result"]
        if not result_path and prompt_file:
            result_path = os.path.abspath(prompt_file) + ".result.md"
        logs_dir = (os.path.dirname(dispatch["run_log"])
                    if dispatch["run_log"] else logs_dir_default)
        worktree = dispatch["worktree"] or gate["worktree"]
        branch = dispatch["branch"] or gate["branch"]
        wake_to = gate["wake_to"]
        wake_agent = gate["wake_agent"]
        server_mode = gate["server_mode"]
        dispatcher_pair = None
        opencode_pair = None

    # Conflicting session signals are never guessed away.
    session_signals = {value for value in (child_session, session_file_child,
                                           dispatch["session_id"]) if value}
    if len(session_signals) > 1:
        return "skipped", {"reason": "conflicting-evidence", "agent": agent,
                           "child_session": child_session}
    if child_session is None:
        child_session = session_file_child or dispatch["session_id"]
    if worktree and not os.path.isabs(worktree):
        worktree = os.path.abspath(worktree)

    current = observe_completion.current_entries(hb)
    terminal = terminal_entry(hb)
    terminal_ts = terminal[0] if terminal else None
    terminal_tag = terminal[1] if terminal else None
    terminal_rest = terminal[2] if terminal else None
    wake_entry_value = wake_entry(hb)
    wake = parse_wake(wake_entry_value)

    def skipped(reason, **extra):
        item = {
            "reason": reason,
            "agent": agent,
            "child_session": child_session,
            "heartbeat": hb_path,
            "run_id": run_id,
            "wake": wake,
        }
        item.update(extra)
        return "skipped", item

    if wake["kind"] == "WAKE":
        return skipped("wake-claimed")

    observer = observer_state(hb_path, proc_table)
    if wake["kind"] is None and wake_to:
        if observer == "live":
            return skipped("wake-pending", process_evidence={
                "mode": mode, "observer": observer})
        if observer == "unknown" and terminal_ts:
            age = now_epoch - (_parse_ts(terminal_ts) or 0)
            if age < WAKE_GRACE_SECONDS:
                return skipped("wake-pending", process_evidence={
                    "mode": mode, "observer": observer})

    # Process liveness — fail to unknown, never to a recovery class.
    if mode == "recovery":
        dispatcher_state = pair_state(dispatcher_pair, proc_table)
        opencode_state = pair_state(opencode_pair, proc_table)
        process_evidence = {
            "mode": "recovery",
            "dispatcher": dispatcher_state,
            "opencode": opencode_state,
            "observer": observer,
        }
        if "live" in (dispatcher_state, opencode_state):
            return skipped("live-process", process_evidence=process_evidence)
        if server_mode == "shared":
            if terminal_tag is None:
                session_ev = session_evidence(con, child_session)
                if session_ev["idle_outcome"] not in TERMINAL_IDLE_OUTCOMES:
                    if proc_table is None:
                        ctx["degraded"] = True
                    return skipped("liveness-unknown",
                                   process_evidence=process_evidence)
        else:
            dispatcher_gone = dispatcher_state == "gone"
            opencode_gone = (opencode_pair is None
                             or opencode_state == "gone")
            if not (dispatcher_gone and opencode_gone):
                if proc_table is None:
                    ctx["degraded"] = True
                return skipped("liveness-unknown",
                               process_evidence=process_evidence)
    else:
        proc_state = legacy_process_state(hb_path, child_session, proc_table)
        process_evidence = {
            "mode": "legacy",
            "process": proc_state,
            "observer": observer,
        }
        if proc_state == "live":
            return skipped("live-process", process_evidence=process_evidence)
        if proc_state == "unknown":
            if proc_table is None:
                ctx["degraded"] = True
            return skipped("liveness-unknown",
                           process_evidence=process_evidence)
        if terminal_tag is None and server_mode != "standalone":
            return skipped("liveness-unknown",
                           process_evidence=process_evidence)

    # Terminal, result, run-log, landing evidence.
    session_ev = session_evidence(con, child_session)
    idle_outcome = session_ev["idle_outcome"]
    result_exists, result_non_empty = _result_file_state(
        result_path if result_path else None)
    result_text_non_empty = bool((session_ev.get("result_text") or "").strip())

    run_log_path, run_match, run_record = match_run_log(
        logs_dir, agent, run_id, terminal_ts, legacy=(mode == "legacy"))
    if run_match == "ambiguous":
        return skipped("run-log-ambiguous",
                       process_evidence=process_evidence)
    if run_match == "conflict":
        return skipped("conflicting-evidence",
                       process_evidence=process_evidence)
    run_log_outcome = run_record.get("outcome") if run_record else None
    if mode == "legacy" and run_record:
        run_id = run_record.get("run_id")

    if terminal_tag == "DONE" and (
            idle_outcome in ("failed", "error", "interrupted", "stopped")
            or run_log_outcome in ("failure", "error", "stopped")):
        return skipped("conflicting-evidence",
                       process_evidence=process_evidence)
    if terminal_tag == "BLOCKED" and run_log_outcome == "success":
        return skipped("conflicting-evidence",
                       process_evidence=process_evidence)

    if terminal_tag == "DONE":
        success_terminal = True
    elif terminal_tag == "BLOCKED":
        success_terminal = False
    else:
        success_terminal = (idle_outcome in SUCCESS_IDLE_OUTCOMES
                            or bool(session_ev.get("terminal_result")))

    landing_state = worktree_landing(worktree, branch)
    result_non_empty = result_non_empty or result_text_non_empty
    evidence_bits = []
    if terminal_tag:
        evidence_bits.append(f"heartbeat terminal {terminal_tag}")
    else:
        evidence_bits.append("no heartbeat terminal")
    if idle_outcome:
        evidence_bits.append(f"idle_outcome={idle_outcome}")
    if session_ev.get("terminal_result"):
        evidence_bits.append("session terminal-result predicate")
    if result_non_empty:
        evidence_bits.append("non-empty result")
    else:
        evidence_bits.append("empty/missing result")
    if wake["kind"]:
        evidence_bits.append(
            f"{wake['kind']} outcome={wake['outcome']}"
            + (f" reason={wake['reason']}" if wake["reason"] else ""))
    if landing_state != "not-configured":
        evidence_bits.append(f"worktree landing={landing_state}")

    terminal_evidence = {
        "heartbeat_terminal": terminal_tag,
        "heartbeat_terminal_rest": terminal_rest,
        "heartbeat_terminal_ts": terminal_ts,
        "session_idle_outcome": idle_outcome,
        "session_terminal_result": bool(session_ev.get("terminal_result")),
        "result_file_exists": result_exists,
        "result_file_non_empty": result_non_empty,
        "result_text_non_empty": result_text_non_empty,
        "run_log_match": run_match,
        "run_log_outcome": run_log_outcome,
        "worktree_landing": landing_state,
    }

    if success_terminal and result_non_empty:
        if landing_state == "landed":
            return skipped("landed", process_evidence=process_evidence,
                           terminal_evidence=terminal_evidence)
        classification = "completed-but-unlanded"
        action = "land"
        if not (result_exists and result_non_empty):
            evidence_bits.append("pending result collection")
        elif worktree is None:
            evidence_bits.append("pending result collection (no worktree)")
        else:
            evidence_bits.append("unlanded worktree changes")
    elif child_session:
        classification = "interrupted"
        action = "resume"
    else:
        classification = "dead"
        action = "inspect"

    finding = {
        "classification": classification,
        "agent": agent,
        "child_session": child_session,
        "heartbeat": hb_path,
        "result": os.path.abspath(result_path) if result_path else None,
        "run_log": run_log_path,
        "worktree": worktree,
        "branch": branch,
        "evidence": "; ".join(evidence_bits),
        "action": action,
        "run_id": run_id,
        "wake": wake,
        "process_evidence": process_evidence,
        "terminal_evidence": terminal_evidence,
    }
    return "finding", finding


# --- public report + CLI -----------------------------------------------------

def build_report(delegation_dir=DEFAULT_DELEGATION_DIR,
                 logs_dir=DEFAULT_LOGS_DIR, db_path=None,
                 heartbeats=None, proc_table=_UNSET, now_epoch=None):
    """Build the schema-v1 reconciliation report. Read-only."""
    if proc_table is _UNSET:
        proc_table = read_proc_table()
    if now_epoch is None:
        now_epoch = time.time()
    ctx = {
        "delegation_dir": delegation_dir,
        "logs_dir": logs_dir,
        "proc_table": proc_table,
        "now_epoch": now_epoch,
        "degraded": proc_table is None,
        "con": None,
    }
    db_target = db_path if db_path is not None else v2.db_path()
    con = open_session_db(db_target)
    ctx["con"] = con
    findings, skipped_items = [], []
    try:
        for hb_path in discover_heartbeats(delegation_dir, heartbeats):
            if not os.path.isfile(hb_path):
                ctx["degraded"] = True
                skipped_items.append({
                    "reason": "missing-heartbeat", "agent": None,
                    "child_session": None, "heartbeat": hb_path,
                    "run_id": None, "wake": parse_wake(None)})
                continue
            hb = watch_agent.read_heartbeat(hb_path)
            if hb is None:
                ctx["degraded"] = True
                skipped_items.append({
                    "reason": "unreadable-heartbeat", "agent": None,
                    "child_session": None, "heartbeat": hb_path,
                    "run_id": None, "wake": parse_wake(None)})
                continue
            try:
                kind, item = _classify_candidate(hb_path, hb, ctx)
            except Exception as exc:  # noqa: BLE001 - per-input degradation
                ctx["degraded"] = True
                kind, item = "skipped", {
                    "reason": "unreadable-input",
                    "agent": None,
                    "child_session": None,
                    "heartbeat": hb_path,
                    "run_id": None,
                    "wake": parse_wake(None),
                    "detail": str(exc)[:200],
                }
            item["heartbeat"] = hb_path
            if kind == "finding":
                findings.append(item)
            else:
                skipped_items.append(item)
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:  # noqa: BLE001 - read-only close
                pass
    return {
        "schema_version": 1,
        "ts": now_iso(),
        "status": "degraded" if ctx["degraded"] else "ok",
        "findings": findings,
        "skipped": skipped_items,
    }


def render_human(report):
    lines = []
    for finding in report["findings"]:
        lines.append(
            f"FINDING {finding['classification']} "
            f"agent={finding.get('agent') or '?'} "
            f"child={finding.get('child_session') or '-'} "
            f"heartbeat={finding['heartbeat']} "
            f"action={finding['action']}")
        lines.append(
            f"  result={finding.get('result') or '-'} "
            f"run_log={finding.get('run_log') or '-'}")
        if finding.get("worktree") or finding.get("branch"):
            lines.append(
                f"  worktree={finding.get('worktree') or '-'} "
                f"branch={finding.get('branch') or '-'}")
        lines.append(f"  evidence={finding.get('evidence') or '-'}")
    for item in report["skipped"]:
        lines.append(
            f"SKIP {item.get('reason')} "
            f"agent={item.get('agent') or '?'} "
            f"child={item.get('child_session') or '-'} "
            f"heartbeat={item.get('heartbeat')}")
    counts = {"completed-but-unlanded": 0, "interrupted": 0, "dead": 0}
    for finding in report["findings"]:
        classification = finding.get("classification")
        if classification in counts:
            counts[classification] += 1
    lines.append(
        f"RECONCILE findings={len(report['findings'])} "
        f"completed-but-unlanded={counts['completed-but-unlanded']} "
        f"interrupted={counts['interrupted']} dead={counts['dead']} "
        f"skipped={len(report['skipped'])}")
    return "\n".join(lines)


def build_parser():
    ap = argparse.ArgumentParser(
        description="Read-only reconciliation sweep for detached dispatches.")
    ap.add_argument("--delegation-dir", default=DEFAULT_DELEGATION_DIR,
                    help="Delegation artifact directory (default "
                         ".scratch/delegation).")
    ap.add_argument("--logs-dir", default=DEFAULT_LOGS_DIR,
                    help="Run-log directory (default logs).")
    ap.add_argument("--db", default=None,
                    help="Session DB path (default: shared adapter discovery).")
    ap.add_argument("--heartbeat", action="append", default=None,
                    metavar="PATH",
                    help="Explicit heartbeat path (repeatable).")
    ap.add_argument("--json", action="store_true",
                    help="Emit the schema-v1 JSON report.")
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        report = build_report(
            delegation_dir=a.delegation_dir, logs_dir=a.logs_dir,
            db_path=a.db, heartbeats=a.heartbeat)
    except Exception as exc:  # noqa: BLE001 - no report could be produced
        print(f"error: reconcile failed: {exc}", file=sys.stderr)
        return 4
    if a.json:
        print(json.dumps(report, sort_keys=True))
    else:
        print(render_human(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
