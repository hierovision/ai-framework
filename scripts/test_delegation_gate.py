#!/usr/bin/env python3
"""Table-driven tests for the delegation-vehicle gate.

Each case runs the CLI in a subprocess and asserts the decision, the exit
code, and the emitted command. Records go to temp paths (or a temp cwd) so
nothing is written into the repo and nothing is dispatched.

Run: python3 scripts/test_delegation_gate.py
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
GATE = os.path.join(HERE, "delegation_gate.py")
REQUIRED_JSON_KEYS = {
    "agent", "vehicle", "request", "refused", "reasons", "command", "record",
    "minutes", "mutating", "external_dirs", "live_observation",
}
RUN_VEHICLE_ROLES = (
    "implementer", "reviewer", "test-writer", "debugger", "skill-author",
    "skill-reviewer", "vision-critic-fast", "vision-critic-final",
)
REQUIRED_RUN_FLAGS = (
    "--detach", "--heartbeat", "--stream-out", "--stream-err",
    "--delegation-to", "--wake-to", "--wake-agent", "--task-label",
    "--agent", "--prompt-file",
)

FAILS = []


def check(name, condition, detail=""):
    print(f"{'PASS' if condition else 'FAIL'} {name}"
          + ("" if condition else f": {detail}"))
    if not condition:
        FAILS.append(name)


def run_gate(args, cwd=None):
    proc = subprocess.run(
        [sys.executable, GATE, *args],
        cwd=cwd or REPO, capture_output=True, text=True,
    )
    return proc


def json_case(args, record):
    proc = run_gate([*args, "--json", "--record", record])
    try:
        return proc, json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return proc, {"_error": str(exc), "_stdout": proc.stdout}


def main():
    with tempfile.TemporaryDirectory(prefix="delegation-gate-") as tmp:
        # --- vehicle decisions -------------------------------------------------
        cases = [
            ("reviewer 0.5 min read-only -> run-vehicle (role)",
             ["--agent", "reviewer", "--minutes", "0.5", "--read-only"],
             "run-vehicle"),
            ("implementer 1 min -> run-vehicle",
             ["--agent", "implementer", "--minutes", "1"],
             "run-vehicle"),
            ("explore 1 min read-only -> subagent",
             ["--agent", "explore", "--minutes", "1", "--read-only"],
             "subagent"),
            ("explore 2 min read-only -> subagent boundary",
             ["--agent", "explore", "--minutes", "2", "--read-only"],
             "subagent"),
            ("explore 2.01 min -> run-vehicle boundary",
             ["--agent", "explore", "--minutes", "2.01", "--read-only"],
             "run-vehicle"),
            ("explore 5 min -> run-vehicle",
             ["--agent", "explore", "--minutes", "5", "--read-only"],
             "run-vehicle"),
            ("explore mutating -> run-vehicle",
             ["--agent", "explore", "--minutes", "1"],
             "run-vehicle"),
            ("explore external dir -> run-vehicle",
             ["--agent", "explore", "--minutes", "1", "--read-only",
              "--external-dir", os.path.join(tmp, "outside")],
             "run-vehicle"),
            ("explore live observation -> run-vehicle",
             ["--agent", "explore", "--minutes", "1", "--read-only",
              "--live-observation"],
             "run-vehicle"),
            ("request run-vehicle for a short consult -> run-vehicle",
             ["--agent", "explore", "--minutes", "0.5", "--read-only",
              "--request", "run-vehicle"],
             "run-vehicle"),
        ]
        for index, (name, args, expected) in enumerate(cases):
            record = os.path.join(tmp, f"case-{index}.json")
            proc, data = json_case(args, record)
            check(f"rc 0: {name}", proc.returncode == 0,
                  (proc.returncode, proc.stderr))
            check(f"vehicle {expected}: {name}",
                  data.get("vehicle") == expected, data)
            check(f"json keys: {name}",
                  REQUIRED_JSON_KEYS <= set(data), sorted(data))

        # --- subagent instruction shape ---------------------------------------
        sub_record = os.path.join(tmp, "subagent.json")
        proc = run_gate(["--agent", "explore", "--minutes", "1",
                         "--read-only", "--record", sub_record])
        check("subagent rc 0", proc.returncode == 0, proc.stderr)
        check("subagent output says subagent", "subagent" in proc.stdout,
              proc.stdout)
        check("subagent output requires background=true",
              "background=true" in proc.stdout, proc.stdout)
        check("subagent output states same-cwd read-only 2-minute constraints",
              all(token in proc.stdout.lower()
                  for token in ("same cwd", "read-only", "2 minutes")),
              proc.stdout)
        quoted = run_gate(
            ["--agent", 'explore"x', "--minutes", "1", "--read-only",
             "--record", os.path.join(tmp, "quoted-agent.json")])
        check("subagent instruction JSON-escapes the agent",
              json.dumps('explore"x') in quoted.stdout, quoted.stdout)

        # --- run-vehicle command carries the required flags -------------------
        rv_record = os.path.join(tmp, "reviewer.json")
        proc, data = json_case(
            ["--agent", "reviewer", "--minutes", "0.5", "--read-only",
             "--parent-session", "ses_orchestrator",
             "--orchestrator-agent", "architect",
             "--task-label", "review pass",
             "--prompt-file", ".scratch/prompt.md"],
            rv_record)
        command = data.get("command", "")
        missing = [flag for flag in REQUIRED_RUN_FLAGS if flag not in command]
        check("run-vehicle command carries every required flag",
              not missing, missing)
        check("run-vehicle command carries the caller values",
              "ses_orchestrator" in command and "architect" in command
              and "review pass" in command
              and ".scratch/prompt.md" in command, command)
        check("run-vehicle default artifact paths are under .scratch/delegation",
              ".scratch/delegation/" in command
              and ".progress" in command
              and ".events" in command
              and ".stderr" in command, command)
        check("run-vehicle command emits no --timeout",
              "--timeout" not in command, command)

        # --- AC1: an estimate never becomes a timeout kill ---------------------
        long_record = os.path.join(tmp, "thirty-minutes.json")
        long_proc, long_data = json_case(
            ["--agent", "explore", "--minutes", "30", "--read-only"],
            long_record)
        long_command = long_data.get("command", "")
        check("30-min decision rc 0", long_proc.returncode == 0,
              long_proc.stderr)
        check("30-min decision uses run-vehicle",
              long_data.get("vehicle") == "run-vehicle", long_data)
        check("30-min command contains no --timeout or derived 1800",
              "--timeout" not in long_command
              and "1800" not in long_command, long_command)
        check("30-min decision and record keep minutes=30",
              long_data.get("minutes") == 30, long_data)
        with open(long_record, encoding="utf-8") as fh:
            long_stored = json.load(fh)
        check("30-min stored record keeps minutes=30",
              long_stored.get("minutes") == 30, long_stored)
        check("30-min decision keeps the exact JSON key set",
              set(long_data) == REQUIRED_JSON_KEYS
              and set(long_stored) == REQUIRED_JSON_KEYS,
              (sorted(long_data), sorted(long_stored)))
        check("30-min decision still states the over-2-minute reason",
              any("expected duration 30 min > 2 min" in reason
                  for reason in long_data.get("reasons", [])), long_data)

        # --- refused subagent requests ---------------------------------------
        for index, role in enumerate(RUN_VEHICLE_ROLES):
            args = ["--agent", role, "--minutes", "0.5", "--read-only",
                    "--request", "subagent"]
            record = os.path.join(tmp, f"refused-{index}.json")
            proc = run_gate([*args, "--record", record])
            check(f"refuses subagent for {role} (rc 2)",
                  proc.returncode == 2, proc.returncode)
            check(f"refusal names the role reason for {role}",
                  "agent role requires the run-vehicle" in proc.stdout,
                  proc.stdout)
            check(f"refusal prints the run-vehicle command for {role}",
                  "--detach" in proc.stdout and "dispatch_agent.py" in proc.stdout,
                  proc.stdout)
            check(f"refusal prints no usable subagent instruction for {role}",
                  "background=true" not in proc.stdout, proc.stdout)
            json_proc, data = json_case(args, record)
            check(f"refusal JSON vehicle is run-vehicle for {role}",
                  json_proc.returncode == 2
                  and data.get("vehicle") == "run-vehicle", data)
            check(f"refusal JSON records request/refused for {role}",
                  data.get("request") == "subagent"
                  and data.get("refused") is True, data)
            check(f"refusal JSON has no subagent command for {role}",
                  "background=true" not in data.get("command", ""), data)

        # Every violation is listed, not just the first.
        multi_args = [
            "--agent", "reviewer", "--minutes", "5", "--read-only",
            "--external-dir", os.path.join(tmp, "outside"),
            "--live-observation", "--request", "subagent",
        ]
        multi_record = os.path.join(tmp, "refused-multi.json")
        multi_proc = run_gate([*multi_args, "--record", multi_record])
        check("multi-violation refusal rc 2", multi_proc.returncode == 2,
              multi_proc.returncode)
        for phrase in ("agent role requires", "expected duration",
                       "external directory", "live observation"):
            check(f"multi-violation lists {phrase}",
                  phrase in multi_proc.stdout, multi_proc.stdout)
        _, multi = json_case(multi_args, multi_record)
        check("multi-violation JSON records request/refused",
              multi.get("request") == "subagent"
              and multi.get("refused") is True, multi)

        # Explicit --mutating is named as such, not as the default.
        explicit = run_gate(["--agent", "explore", "--minutes", "1",
                             "--mutating", "--record",
                             os.path.join(tmp, "explicit-mutating.json")])
        check("explicit --mutating is named in the reason",
              "(--mutating)" in explicit.stdout, explicit.stdout)

        # --- usage error ------------------------------------------------------
        proc = run_gate(["--agent", "explore", "--read-only",
                         "--record", os.path.join(tmp, "no-minutes.json")])
        check("missing --minutes -> rc 2", proc.returncode == 2, proc.returncode)

        # --- AC5: --minutes help + docstring describe metadata, not a kill ----
        help_proc = run_gate(["--help"])
        help_text = " ".join(help_proc.stdout.lower().split())
        check("gate --help describes minutes as metadata", help_proc.returncode == 0
              and "--minutes" in help_text
              and "metadata" in help_text
              and "not a kill input" in help_text, help_proc.stdout)
        with open(GATE, encoding="utf-8") as fh:
            doc = ast.get_docstring(ast.parse(fh.read())) or ""
        doc_text = " ".join(doc.lower().split())
        check("gate docstring describes minutes as estimate metadata, never a kill input",
              "estimate" in doc_text and "metadata" in doc_text
              and "never a kill input" in doc_text, doc)
        check("gate docstring no longer lists --timeout as an emitted flag",
              "--wake-agent --task-label --timeout" not in doc_text, doc)

        # --- JSON shape, record parity, default record path -------------------
        parity_record = os.path.join(tmp, "parity.json")
        proc, data = json_case(
            ["--agent", "explore", "--minutes", "1", "--read-only"],
            parity_record)
        check("json shape is exactly the stable object",
              set(data) == REQUIRED_JSON_KEYS, sorted(data))
        with open(parity_record, encoding="utf-8") as fh:
            stored = json.load(fh)
        check("record file matches the JSON decision", stored == data,
              (stored, data))

        default_cwd = os.path.join(tmp, "cwd")
        os.makedirs(default_cwd)
        proc = run_gate(
            ["--agent", "explore", "--minutes", "1", "--read-only", "--json"],
            cwd=default_cwd)
        data = json.loads(proc.stdout)
        rel = data["record"].replace(os.sep, "/")
        check("default record path stays under .scratch/delegation/",
              rel.startswith(".scratch/delegation/")
              and rel.endswith(".json"), rel)
        check("default record file is written",
              os.path.isfile(os.path.join(default_cwd, data["record"])),
              data["record"])

    print(f"\n{len(FAILS)} failure(s)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
