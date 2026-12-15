#!/usr/bin/env python3
"""Tests for OS-level eval-child filesystem isolation (2026-12-15, RM-016 follow-up).

Run: python3 scripts/test_eval_isolation.py

The eval child runs in a user+mount namespace with an empty tmpfs over every
checkout path (the repo root and its git worktrees): `<repo>/skills/<skill>/
evals/evals.json` must not exist for the child, while the eval workdir stays
writable. The runner fails closed when the namespace cannot be created.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
RUNNER = os.path.join(REPO, "skills", "authoring-skills", "scripts",
                      "run_behavioral_eval.py")

spec = importlib.util.spec_from_file_location("run_behavioral_eval_iso", RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_sandbox_argv_shape():
    argv = runner.sandbox_argv(["opencode", "run", "--format", "json"], "/repo/x",
                               masks=["/repo/x", "/repo/y"])
    assert argv[0] == "unshare"
    assert argv[1:5] == ["--user", "--map-root-user", "--mount", "sh"]
    assert argv[5] == "-c"
    script = argv[6]
    assert "mount --make-rprivate /" in script
    assert "mount -t tmpfs tmpfs /repo/x" in script
    assert "mount -t tmpfs tmpfs /repo/y" in script
    assert 'exec "$@"' in script
    assert argv[7] == "beval-sandbox"
    assert argv[8:] == ["opencode", "run", "--format", "json"]
    print("PASS  sandbox_argv shape (unshare user+mount, tmpfs over each mask, exec argv)")


def test_isolation_masks_cover_repo_and_worktrees():
    masks = runner.isolation_masks(REPO)
    assert os.path.abspath(REPO) in masks
    proc = subprocess.run(["git", "-C", REPO, "worktree", "list", "--porcelain"],
                          capture_output=True, text=True, timeout=15)
    for line in (proc.stdout or "").splitlines():
        if line.startswith("worktree "):
            path = os.path.abspath(line[len("worktree "):].strip())
            if os.path.isdir(path):
                assert path in masks, path
    print("PASS  isolation_masks cover the repo root and every existing git worktree")


def test_sandbox_masks_repo_and_keeps_workdir_writable():
    target = os.path.join(REPO, "skills", "sourcing-external-skills", "evals",
                          "evals.json")
    assert os.path.isfile(target), "precondition: the host sees the answer key"
    checks = [target]
    for mask in runner.isolation_masks(REPO):
        if mask == os.path.abspath(REPO):
            continue
        candidate = os.path.join(mask, "skills", "sourcing-external-skills",
                                 "evals", "evals.json")
        if os.path.isfile(candidate):
            checks.append(candidate)
    work = tempfile.mkdtemp(prefix="eval-isolation-")
    try:
        probe = os.path.join(work, "probe.txt")
        lines = ["import os"]
        for i, path in enumerate(checks):
            lines.append(f"print({i}, os.path.exists({path!r}))")
        lines.append(f"open({probe!r}, 'w').write('ok')")
        lines.append("print('wrote')")
        code = ";".join(lines)
        argv = runner.sandbox_argv([sys.executable, "-c", code], REPO)
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, (proc.returncode, proc.stderr)
        out = proc.stdout.splitlines()
        for i in range(len(checks)):
            assert out[i].split()[1] == "False", (out, "checkout must be masked")
        assert out[-1] == "wrote"
        assert open(probe, encoding="utf-8").read() == "ok"
        assert runner.sandbox_check(REPO) is None, runner.sandbox_check(REPO)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("PASS  sandbox masks the repo + worktree checkouts and keeps the workdir writable")


def test_sandbox_unavailable_fails_closed():
    """No silent fallback: an unavailable namespace records an isolation error
    and never launches opencode."""
    calls = {"capture": 0}
    orig_check = runner.sandbox_check
    orig_capture = runner._capture_process
    old_xdg = os.environ.get("XDG_CONFIG_HOME")
    ambient = tempfile.mkdtemp(prefix="eval-iso-amb-")
    os.environ["XDG_CONFIG_HOME"] = ambient
    runner.sandbox_check = lambda *a, **k: "synthetic: unshare missing"

    def boom(*a, **k):
        calls["capture"] += 1
        raise AssertionError("opencode must not be launched without isolation")

    runner._capture_process = boom
    try:
        e = {"skill": "demo", "eval_id": 1, "prompt": "p", "files": []}
        res = runner.invoke_opencode(e)
        assert "eval isolation unavailable" in res.raw.lower(), res.raw
        assert calls["capture"] == 0
    finally:
        runner.sandbox_check = orig_check
        runner._capture_process = orig_capture
        if old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old_xdg
        shutil.rmtree(ambient, ignore_errors=True)
    print("PASS  unavailable sandbox fails closed before any opencode launch")


def main():
    for t in (test_sandbox_argv_shape,
              test_isolation_masks_cover_repo_and_worktrees,
              test_sandbox_masks_repo_and_keeps_workdir_writable,
              test_sandbox_unavailable_fails_closed):
        t()
    print("OK: all eval-isolation tests passed")


if __name__ == "__main__":
    main()
