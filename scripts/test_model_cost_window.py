#!/usr/bin/env python3
"""Tests for scripts/model_cost_window.py (RM-082 cost-aware routing).

Run: python3 scripts/test_model_cost_window.py

Hermetic: fixture sqlite DB + fixture catalog, no model, no network. Reproduces
the recorded 2026-12-14 window figures (argon $5.33 / 68.6%, kimi $2.36 /
30.4%, deepseek $0.08 / 1.0%, total $7.77) and the CLI exit-code contract.
"""
import datetime
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "model_cost_window.py")

spec = importlib.util.spec_from_file_location("model_cost_window", SCRIPT)
mcw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcw)

CATALOG = {"opencode-go": {"models": {
    "gemini-4-argon": {"cost": {"input": 2.0, "output": 10.0, "cache_read": 0.1}},
    "kimi-k3.1-pro": {"cost": {"input": 2.0, "output": 10.0, "cache_read": 0.2,
                               "cache_write": 2.0}},
    "mimo-v2.6-pro": {"cost": {"input": 0.435, "output": 0.87,
                               "cache_read": 0.003625}},
    "minimax-m3": {"cost": {"input": 0.30, "output": 1.20, "cache_read": 0.06}},
    "deepseek-v4.1-flash": {"cost": {"input": 0.15, "output": 0.60,
                                     "cache_read": 0.003}},
}}}

AT = int(datetime.datetime(2026, 12, 14, 13, 0,
                           tzinfo=datetime.timezone.utc).timestamp() * 1000)
END = "2026-12-14T14:37:00Z"


def _mk_db(extra_rows=()):
    d = tempfile.mkdtemp(prefix="cost-window-")
    path = os.path.join(d, "opencode.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE session_message ("
                "id INTEGER PRIMARY KEY, session_id TEXT, type TEXT, "
                "seq INTEGER, time_created INTEGER, data TEXT)")
    rows = [
        ("argon", {"providerID": "opencode-go", "id": "gemini-4-argon"},
         {"input": 1609558, "output": 19514, "reasoning": 0,
          "cache": {"read": 19110885, "write": 0}}),
        ("kimi", {"providerID": "opencode-go", "id": "kimi-k3.1-pro"},
         {"input": 306085, "output": 13806, "reasoning": 24452,
          "cache": {"read": 3695104, "write": 314368}}),
        ("ds", {"providerID": "opencode-go", "id": "deepseek-v4.1-flash"},
         {"input": 175464, "output": 25318, "reasoning": 28559,
          "cache": {"read": 6989440, "write": 0}}),
    ]
    seq = 0
    for name, model, tokens in rows:
        seq += 1
        con.execute(
            "INSERT INTO session_message (session_id, type, seq, time_created,"
            " data) VALUES (?, 'assistant', ?, ?, ?)",
            (name, seq, AT, json.dumps({"model": model, "tokens": tokens})))
    for session, ts, data in extra_rows:
        seq += 1
        con.execute(
            "INSERT INTO session_message (session_id, type, seq, time_created,"
            " data) VALUES (?, 'assistant', ?, ?, ?)",
            (session, seq, ts, json.dumps(data)))
    con.commit()
    con.close()
    return d, path


def _catalog():
    d = tempfile.mkdtemp(prefix="cost-cat-")
    path = os.path.join(d, "models.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(CATALOG, fh)
    return path


def test_reproduces_2026_12_14_window():
    d, db = _mk_db()
    report = mcw.build_report(db=db, catalog_path=_catalog(),
                              end_ms=mcw.parse_rfc3339_ms(END), hours=5)
    rows = {r["model"]: r for r in report["rows"]}
    assert rows["gemini-4-argon"]["usd"] == 5.3253, rows["gemini-4-argon"]
    assert rows["kimi-k3.1-pro"]["usd"] == 2.3625, rows["kimi-k3.1-pro"]
    assert rows["deepseek-v4.1-flash"]["usd"] == 0.0796, rows["deepseek-v4.1-flash"]
    assert round(report["total_usd"], 2) == 7.77, report["total_usd"]
    assert rows["gemini-4-argon"]["share"] == 68.6, rows["gemini-4-argon"]
    assert rows["kimi-k3.1-pro"]["share"] == 30.4, rows["kimi-k3.1-pro"]
    assert rows["deepseek-v4.1-flash"]["share"] == 1.0, rows["deepseek-v4.1-flash"]
    assert [r["model"] for r in report["rows"]][0] == "gemini-4-argon"
    print("PASS  reproduces the 2026-12-14 window: $5.33 / $2.36 / $0.08 = $7.77")


def test_window_boundaries_and_provider_filter():
    old = AT - 6 * 3600 * 1000          # six hours old: outside a 5h window
    extra = [
        ("old", old, {"model": {"providerID": "opencode-go",
                                "id": "deepseek-v4.1-flash"},
                      "tokens": {"input": 10 ** 9, "output": 0}}),
        ("direct", AT, {"model": {"providerID": "deepseek",
                                  "id": "deepseek-flash"},
                        "tokens": {"input": 10 ** 9, "output": 0}}),
        ("mystery", AT, {"model": {"providerID": "opencode-go",
                                   "id": "mystery-model"},
                         "tokens": {"input": 123, "output": 4}}),
    ]
    d, db = _mk_db(extra)
    report = mcw.build_report(db=db, catalog_path=_catalog(),
                              end_ms=mcw.parse_rfc3339_ms(END), hours=5)
    assert report["total_usd"] < 8, report["total_usd"]  # old 1e9 row excluded
    assert "mystery-model" in report["unpriced_models"], report["unpriced_models"]
    assert not any("deepseek-flash" == r["model"] for r in report["rows"])
    print("PASS  window boundaries + provider filter + unpriced listing")


def test_cli_exit_codes_and_json():
    d, db = _mk_db()
    cat = _catalog()
    base = [sys.executable, SCRIPT, "--db", db, "--catalog", cat,
            "--end", END, "--hours", "5"]
    over = subprocess.run(base + ["--warn-usd", "5"], capture_output=True, text=True)
    assert over.returncode == 2, (over.returncode, over.stderr)
    assert "TOTAL $7.77" in over.stdout, over.stdout
    under = subprocess.run(base + ["--warn-usd", "10"], capture_output=True, text=True)
    assert under.returncode == 0, (under.returncode, under.stderr)
    js = subprocess.run(base + ["--json"], capture_output=True, text=True)
    data = json.loads(js.stdout)
    assert round(data["total_usd"], 2) == 7.77, data["total_usd"]
    assert {r["model"] for r in data["rows"]} == {
        "gemini-4-argon", "kimi-k3.1-pro", "deepseek-v4.1-flash"}
    print("PASS  CLI exit 2 over --warn-usd, 0 under, --json shape")


def test_read_only_connection_writes_nothing():
    d, db = _mk_db()
    before = hashlib.sha256(open(db, "rb").read()).hexdigest()
    os.chmod(db, 0o444)
    try:
        report = mcw.build_report(db=db, catalog_path=_catalog(),
                                  end_ms=mcw.parse_rfc3339_ms(END), hours=5)
        assert report["total_usd"] > 0
    finally:
        os.chmod(db, 0o644)
    after = hashlib.sha256(open(db, "rb").read()).hexdigest()
    assert before == after, "the report must not modify the database"
    print("PASS  read-only connection: read-only file works, bytes unchanged")


def main():
    for t in (test_reproduces_2026_12_14_window,
              test_window_boundaries_and_provider_filter,
              test_cli_exit_codes_and_json,
              test_read_only_connection_writes_nothing):
        t()
    print("OK: all model_cost_window tests passed")


if __name__ == "__main__":
    main()
