#!/usr/bin/env python3
"""Run the behavioral (fresh-agent) eval suite and gate on regressions.

For every skill's `evals/evals.json`, launch a fresh agent session with the
skill installed, capture its `opencode run --format json` event stream, and
assert its typed `expect` block (RM-003 pass 5). Any miss fails the build and
writes an `eval_pass=false` run-log record via RM-001's `log_run.py` (single
source of truth — the schema is NOT redefined here).

Typed assertion protocol (RM-003 pass 5 / AC16–AC21): an eval may carry an
`expect` block with up to three closed classes —
`action` (tool-event predicates over the event stream), `artifact` (a written
file + key phrases in its content), `text` (a key phrase in the final
response). `expect` wins when present; an eval without it falls back to the
legacy `expected_behavior` substring path (text-class, flagged legacy). The
stream is newline-delimited JSON: a text event carries
`part.type='text'`/`.text`; a tool event carries `part.type='tool'`/`.tool`
with `state.input` args. A stream parse failure fails closed (never a silent
pass). See `../references/eval-assertions.md` for the full schema.

Offline gate: the assertion logic + listing/subset logic are pure and
testable without a model (see test_runner.py, which injects a stub agent).
The real agent invocation (`invoke_opencode`) is only used in CI, where the
model-access credential (a repository secret) is present.

Free-tier adherence (GitHub Free, private repo): the companion workflow runs
WEEKLY (not nightly) and supports `--limit` / `--skill` subset sharding so a
full run stays within the 2,000 min/month cap.

Deferral: evals flagged `deferred: true` (real-browser / harness-unavailable)
are excluded from the default run. `default_model_tier` (top-level) selects the
tier; both are additive, backward-compatible extensions to the eval protocol.

Two-tier marker selection (RM-003 pass 4): `--default` runs each selected
skill's `"default": true` canary (fallback: first eval in file order);
`--core` runs the `"core": true` evals (the six core skills). The selected
paths ignore `--limit` (sharding only). See AC6 / AC12.
"""
import argparse
import datetime
import fnmatch
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import signal
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.realpath(__file__))  # skills/authoring-skills/scripts
SKILLS_ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
OBSERVE_SCRIPTS = os.path.join(SKILLS_ROOT, "observing-runs", "scripts")
if OBSERVE_SCRIPTS not in sys.path:
    sys.path.insert(0, OBSERVE_SCRIPTS)
import log_run  # RM-001 single source of truth (AC2)
import redact  # RM-073 P1-2: pattern redaction shared with the run log

# Repo-root scripts/ (quarantine.py lives there per the plan's Files to Create).
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
_SCRIPTS_DIR = os.path.join(_REPO_ROOT, "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import quarantine  # RM-003 AC9 single source of truth for quarantine state
import opencode_v2 as v2  # V2 permission helpers (RM-016 sanitized staging)

DETAIL_MAX = log_run.DETAIL_MAX

# RM-003 AC9: one retry per eval on a *transient* failure, with backoff.
RETRY_BACKOFF_SECONDS = (2, 5)
# Fresh-session retry backoff (2026-09-28, RM-021): the dominant dead-session
# class is model-catalog resolution failing right after a fresh runner starts;
# immediate retries all re-hit the unloaded catalog (three attempts spanned 4s
# in CI, each dying in ~2s). A short then longer wait lets resolution settle.
FRESH_RETRY_BACKOFF_SECONDS = (5, 15)
# The resolved cause the opencode server logs for that class. The event stream
# carries only the wrapper (`UnknownError: Unexpected server error`); the real
# error is `ProviderModelNotFoundError: Model not found: <id>`.
# RM-085 follow-up (2026-12-24): OpenCode v2 emits an exact structured
# `provider.no-route` error type for a model that cannot be routed; it is the
# same model-resolution class. Match only the exact token — another
# `provider.*` type or the `Model unavailable` message text alone is not it.
MODEL_RESOLUTION_RE = re.compile(
    r"Model not found|ProviderModelNotFound"
    r"|(?<![A-Za-z0-9_.-])provider\.no-route(?![A-Za-z0-9_.-])",
    re.I,
)
TRANSIENT_RE = re.compile(
    r"timeout|timed out|rate.?limit|too many requests|\b429\b|\b50[23]\b|"
    r"unavailable|connection (refused|reset|error)|econnreset|fetch failed",
    re.IGNORECASE,
)
# Zero-event stall shapes (CI 2026-10-31): a timed-out invocation carries its own
# raw marker with the first stdout line it managed to produce, if any. That
# first-line latency separates lane degradation (the lane answered late or not
# at all: 3268-5916ms observed in CI run 41234368868, job 124635016575) from a
# launch/env failure (no first line at all).
STALL_RAW_MARKER = "eval stall:"
STALL_FIRST_LINE_RAW_RE = re.compile(r"first stdout line:\s*(\d+)\s*ms",
                                     re.IGNORECASE)
STALL_NO_FIRST_LINE = "stall (no first line)"
STALL_SIGNATURE_RE = re.compile(r"stall \(first line \d+ms\)")

# RM-056: log-proven per-run eval lane fallback. On a MODEL/opencode-service
# degradation (proven from the run's own log records first), a run switches —
# for that run only, never a re-bind — to the deepseek-v4.1-flash direct API
# lane. Every switch is recorded and marked in the eval report so pass rates
# stay comparable. See .opencode/plans/rm-056-eval-lane-fallback.md.
FALLBACK_DEFAULT_MODEL = "deepseek/deepseek-flash"
FALLBACK_EVIDENCE_PREFIX = "lane-degradation-evidence: "
FALLBACK_SWITCH_PREFIX = "lane-switch: "
FALLBACK_CEILING_PREFIX = "lane-fallback-ceiling: "

# RM-079: a provider quota window is INFRASTRUCTURE, never a content verdict.
# The terminal record carries this prefix with `outcome="error"` and
# `eval_pass=None`, so aggregators never count it as a pass or a failure.
QUOTA_DETAIL_PREFIX = "provider-quota: "
RESUME_QUEUE_FILENAME = "provider-quota-resume.json"
RESUME_QUEUE_SCHEMA_VERSION = 1
# RM-016 staging excludes (well-known answer-key and dependency-cache trees).
SKILL_STAGE_EXCLUDES = ("evals", "node_modules", "__pycache__", ".scratch")
CACHE_STAGE_EXCLUDES = ("node_modules", "__pycache__", ".scratch")


def fallback_config(environ):
    """RM-056 D1 constants (env-overridable so workflows need no runner edits)."""
    def _int(name, default):
        try:
            return int(environ.get(name, default))
        except (TypeError, ValueError):
            return default

    def _float(name, default):
        try:
            return float(environ.get(name, default))
        except (TypeError, ValueError):
            return default

    return {
        "enabled": bool(environ.get("BEVAL_FALLBACK_ENABLED")),
        "model": environ.get("BEVAL_FALLBACK_MODEL", FALLBACK_DEFAULT_MODEL),
        "deaths": _int("BEVAL_FALLBACK_DEATHS", 3),
        "infra_share": _float("BEVAL_FALLBACK_INFRA_SHARE", 50),
        "min_attempted": _int("BEVAL_FALLBACK_MIN_ATTEMPTED", 6),
        "eval_deaths": _int("BEVAL_FALLBACK_EVAL_DEATHS", 3),
        "max_reruns": _int("BEVAL_FALLBACK_MAX_RERUNS", 1),
        "ceiling_usd": _float("BEVAL_FALLBACK_RUN_CEILING_USD", 3.00),
        "review_after": _int("BEVAL_FALLBACK_REVIEW_AFTER", 2),
        "review_window_days": _int("BEVAL_FALLBACK_REVIEW_WINDOW_DAYS", 30),
        "review_cover": _float("BEVAL_FALLBACK_REVIEW_COVER", 50),
    }


def load_skill_evals(skills_root):
    """Yield normalized eval entries from every skill's evals/evals.json."""
    out = []
    if not os.path.isdir(skills_root):
        return out
    for name in sorted(os.listdir(skills_root)):
        ev_path = os.path.join(skills_root, name, "evals", "evals.json")
        if not os.path.isfile(ev_path):
            continue
        try:
            data = json.load(open(ev_path, encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        tier = data.get("default_model_tier", "free")
        for e in data.get("evals", []):
            out.append({
                "skill": name,
                "eval_id": e.get("id"),
                "prompt": e.get("prompt", ""),
                "expected_behavior": e.get("expected_behavior", []),
                # RM-003 pass 5 typed assertions (AC16/AC21): a closed
                # action/artifact/text block; wins over expected_behavior.
                "expect": e.get("expect"),
                "deferred": bool(e.get("deferred", False)),
                "model_tier": e.get("default_model_tier", tier),
                # AC1 (D2): whether a marker was actually DECLARED (per-eval or
                # top-level). The loader's "free" fallback above is not a
                # declaration, so the tier-conflict warning only fires for a
                # real manifest intent.
                "tier_declared": ("default_model_tier" in e
                                  or "default_model_tier" in data),
                "files": e.get("files", []),
                # RM-021 AC6 (2026-10-04): per-eval stall budget; dropping it
                # here silently fell back to 240 s in the first CI rerun.
                "timeout": e.get("timeout"),
                # RM-003 pass 4 two-tier markers (AC12): `default` = the
                # skill's per-change canary; `core` = a harness-change canary.
                "default": bool(e.get("default", False)),
                "core": bool(e.get("core", False)),
            })
    return out


def eval_key(e):
    """Stable quarantine key for one eval."""
    return f"{e['skill']}#{e['eval_id']}"


def filter_evals(evals, include_deferred=False, limit=None, skill=None,
                 ci_mode=False, quarantined=None, include_quarantine=False,
                 default_only=False, core_only=False):
    """Select the eval set.

    `skill` accepts a single name or a list (repeatable `--skill`), so the
    Layer 3 workflow can run several changed skills in one invocation.
    `quarantined` is a set of `skill#eval_id` keys excluded by default
    (RM-003 AC9); pass `include_quarantine=True` to run them anyway.

    Two-tier marker selection (RM-003 pass 4, AC6/AC12):
    - `default_only` (`--default`): per selected skill, keep exactly that
      skill's `"default": true` eval; when a skill has no marker, fall back to
      its first eval in file order (deterministic; never empty).
    - `core_only` (`--core`): keep only evals carrying `"core": true`.
    The marker-selected paths ignore `limit`; `limit` is retained for sharding
    only (AC8).
    """
    if isinstance(skill, str):
        skill = [skill]
    out = []
    for e in evals:
        if e["deferred"]:
            if not include_deferred:
                continue
        elif ci_mode and e["model_tier"] in ("go", "zen"):
            continue  # paid tiers excluded from CI by rm-002 Model-cost policy
        if quarantined and not include_quarantine and eval_key(e) in quarantined:
            continue  # RM-003 AC9 quarantine
        out.append(e)
    if skill:
        out = [e for e in out if e["skill"] in skill]
    if core_only:
        out = [e for e in out if e.get("core")]
    elif default_only:
        by_skill = {}
        for e in out:
            by_skill.setdefault(e["skill"], []).append(e)
        kept = []
        for items in by_skill.values():
            marked = [x for x in items if x.get("default")]
            kept.append(marked[0] if marked else items[0])  # marker, else first
        keep_ids = {id(x) for x in kept}
        out = [e for e in out if id(e) in keep_ids]
    if limit is not None and not (default_only or core_only):
        out = out[:limit]
    return out


def is_transient(text):
    """True when an eval output/detail carries a transient-failure indicator."""
    return bool(TRANSIENT_RE.search(text or ""))


# ---------------------------------------------------------------------------
# RM-079: structured provider-quota detection (pure; no model, no network).
#
# A quota window is infrastructure, not a content verdict: the runner must
# stop the affected attempt and checkpoint the run instead of retrying,
# continuing, asserting, or quarantining. The detector reads ONLY structured
# error evidence — an error-type event's `error` object, or an HTTP 429 line in
# the captured server stderr — so agent prose, text events, and tool output
# that merely quote `provider.go-limit` or `429` never trigger it.
# ---------------------------------------------------------------------------

QUOTA_TYPE_RE = re.compile(r"go-limit|rate.?limit|quota|too many requests", re.I)
QUOTA_STDERR_RE = re.compile(
    r"\b429\b|too many requests|rate.?limit|go-limit|quota", re.I)


def _int_value(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _rfc3339_to_epoch_ms(value):
    """Parse an RFC3339 timestamp to epoch milliseconds (None when unparsable)."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.timestamp() * 1000)


def _explicit_reset_ms(err, ev):
    """An explicit reset instant wins over timestamp-plus-retry arithmetic."""
    for source in (err, ev):
        if not isinstance(source, dict):
            continue
        for key in ("resetAtEpochMs", "reset_at_epoch_ms", "resetAtMs",
                    "reset_at_ms"):
            value = _int_value(source.get(key))
            if value:
                return value
        for key in ("resetAt", "reset_at", "reset"):
            value = _rfc3339_to_epoch_ms(source.get(key))
            if value:
                return value
    return None


def _quota_signal(type_name, status, observed, retry, reset):
    return {
        "type": type_name or "provider.go-limit",
        "status": status if status is not None else 429,
        "observed_at_epoch_ms": observed,
        "retry_after_ms": retry,
        "reset_at_epoch_ms": reset,
    }


def _quota_from_events(events):
    for ev in events or []:
        if ev.get("type") != "error":
            continue
        err = ev.get("error")
        if not isinstance(err, dict):
            continue
        type_name = str(err.get("type") or err.get("name") or "")
        status = _int_value(err.get("status")
                            if err.get("status") is not None
                            else err.get("statusCode"))
        structured = bool(QUOTA_TYPE_RE.search(type_name))
        if not structured and status != 429:
            continue
        if status == 429 and not structured:
            # A bare 429 wrapper is only quota when the payload names the class;
            # otherwise it stays an ordinary transient/provider error.
            if not QUOTA_TYPE_RE.search(json.dumps(err)):
                continue
        observed = _int_value(ev.get("timestamp"))
        retry = _int_value(err.get("retryAfterMs")
                           if err.get("retryAfterMs") is not None
                           else err.get("retry_after_ms"))
        reset = _explicit_reset_ms(err, ev)
        if reset is None and observed is not None and retry is not None:
            reset = observed + retry
        return _quota_signal(type_name, status, observed, retry, reset)
    return None


def _quota_from_stderr(stderr):
    for line in (stderr or "").splitlines():
        if not QUOTA_STDERR_RE.search(line):
            continue
        retry = None
        m = re.search(r"retry[-_ ]?after(?:_ms)?\s*[:=]\s*(\d+)", line, re.I)
        if m:
            seconds = not re.search(r"ms", m.group(0), re.I)
            retry = int(m.group(1)) * (1000 if seconds else 1)
        m_ms = re.search(r"retryAfterMs\"?\s*[:=]\s*(\d+)", line)
        if m_ms:
            retry = int(m_ms.group(1))
        reset = None
        m_rfc = re.search(
            r"reset(?:_at)?\D{0,4}(\d{4}-\d{2}-\d{2}T[0-9:.]+Z?)", line, re.I)
        if m_rfc:
            reset = _rfc3339_to_epoch_ms(m_rfc.group(1))
        if reset is None:
            m_reset = re.search(
                r"(?:x-ratelimit-reset|reset|reset_at)\D{0,4}(\d{10,13})",
                line, re.I)
            if m_reset:
                raw = int(m_reset.group(1))
                reset = raw * 1000 if raw < 10 ** 12 else raw
        type_name = "provider.go-limit"
        m_type = re.search(r"(provider\.go-limit|rate.?limit|429)", line, re.I)
        if m_type and "429" in m_type.group(0):
            type_name = "provider.go-limit"
        status = 429 if re.search(r"\b429\b|too many requests", line, re.I) else None
        return _quota_signal(type_name, status, None, retry, reset)
    return None


def detect_provider_quota(ctx):
    """Return sanitized quota metadata, or None (see RM-079).

    Structured error events are checked first (a real provider event); the
    server stderr is the fallback shape. Text events, tool-event input, and
    agent prose never reach either surface.
    """
    signal = _quota_from_events(ctx.get("events"))
    if signal:
        return signal
    return _quota_from_stderr(ctx.get("stderr"))


def quota_detail(signal):
    """Bounded `provider-quota: ` detail line: structured fields only."""
    signal = signal or {}
    parts = [
        f"type={signal.get('type')}",
        f"status={signal.get('status')}",
        f"retry_after_ms={signal.get('retry_after_ms')}",
        f"reset_at_epoch_ms={signal.get('reset_at_epoch_ms')}",
        f"observed_at_epoch_ms={signal.get('observed_at_epoch_ms')}",
    ]
    return (QUOTA_DETAIL_PREFIX + " ".join(parts))[:DETAIL_MAX]


def _dead_session(ctx):
    """True when the last invocation died without doing any work.

    Two shapes observed in CI (2026-09-28):
    - a stream whose only event is a provider error (e.g. `UnknownError` on a
      resumed session whose previous turn ended on rejected tool calls);
    - a stall with no events (timeout / connection error).

    Content misses — an agent that acted and missed assertions — are NOT dead
    sessions: those route to continuations/quarantine, never to a fresh retry.
    """
    events = ctx.get("events") or []
    if events:
        return all(ev.get("type") == "error" for ev in events)
    return is_transient((ctx.get("raw") or "") + " " + (ctx.get("stderr") or ""))


def _error_signature(ctx):
    """Compact, failure-only signature of a dead session's cause.

    2026-09-28 (RM-021): the run log used to say only "fatal stream", which
    hid the actual provider/opencode error. 44/117 persisted failure streams
    in weekly run 36455843309 carried exactly one event —
    `UnknownError: Unexpected server error ... ref=err_*` — and that cause is
    what the report must aggregate. Returns e.g. `UnknownError ref=err_abc`.

    A zero-event stall is its own class (fixed 2026-11-01 after the 2026-10-31
    CI stalls): before this, it fell through to the opaque `no events`, which
    the provider classifier rejects — so a stalled Go lane was retried instead
    of switching lanes. The raw timeout marker names the first stdout line,
    which is the lane-versus-launch discriminator; see
    `is_provider_classed_error`.
    """
    for ev in (ctx.get("events") or []):
        if ev.get("type") == "error":
            err = ev.get("error") or {}
            name = err.get("name")
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            ref = (data or {}).get("ref")
            if name:
                base = name + (f" ref={ref}" if ref else "")
            elif err.get("type"):
                # OpenCode v2 structured error shape (RM-085 follow-up): it
                # carries `error.type`/`error.message` with no legacy
                # `error.name`/`data.ref`. Name both tokens so the bounded
                # run-log detail says `provider.no-route: ...` instead of the
                # opaque `error`.
                base = str(err.get("type"))
                message = err.get("message")
                if message:
                    base += f": {message}"
            else:
                base = "error" + (f" ref={ref}" if ref else "")
            cause = _resolved_cause(ctx.get("stderr") or "")
            return base + (f" ({cause})" if cause else "")
    raw = ctx.get("raw") or ""
    if STALL_RAW_MARKER in raw:
        m = STALL_FIRST_LINE_RAW_RE.search(raw)
        if m:
            return f"stall (first line {m.group(1)}ms)"
        return STALL_NO_FIRST_LINE
    return "no events"


def _redact(text):
    """Strip provider credentials from diagnostic text before persistence.

    2026-09-28: extracted from `_persist_event_streams` so server-log capture
    (stderr) passes through the same redaction as event streams — error text
    can echo env values.

    RM-073 P1-2 (2026-11-06): the three-value match is now pattern-based (the
    shared `redact` module: `sk-`, `xoxb-`, `ghp_`, `github_pat_`,
    `sb_secret_`, `AKIA…`, PEM blocks) and additionally masks the values of
    the provider keys this process owns — including
    `OPENCODE_CONFIG_CONTENT`, which can embed a key.
    """
    values = redact.env_secret_values()
    return redact.redact(text, values=values)


# AC3 (2026-12-18 weekly-eval-recovery): a timeout used to discard the partial
# stdout stream, so timeout artifacts could not name the last emitted event.
# Retain a bounded, redacted partial-stdout section after the server stderr;
# the synthetic raw stall stream (`EvalResult.raw`) is unchanged.
TIMEOUT_STDERR_MAX = 4096
TIMEOUT_PARTIAL_STDOUT_MAX = 2048
TIMEOUT_PARTIAL_STDOUT_MARKER = "--- partial stdout (timeout; bounded) ---"


def _timeout_stderr(stderr, stdout):
    """Bounded, redacted server stderr plus a marked partial-stdout section.

    The marker and partial prefix stay intact within the existing 4096-char
    stderr bound; the server stderr is truncated to the remaining budget so
    both channels survive when a stall produced output.
    """
    server = _redact(stderr or "")
    partial = _redact(stdout or "")
    if not partial:
        return server[:TIMEOUT_STDERR_MAX]
    section = (TIMEOUT_PARTIAL_STDOUT_MARKER + "\n"
               + partial[:TIMEOUT_PARTIAL_STDOUT_MAX])
    budget = max(0, TIMEOUT_STDERR_MAX - len(section) - 1)
    prefix = server[:budget]
    if not prefix:
        return section[:TIMEOUT_STDERR_MAX]
    return (prefix + "\n" + section)[:TIMEOUT_STDERR_MAX]


def assert_behavior(expected, output):
    """Return the list of expected strings NOT found.

    Case-insensitive substring after whitespace normalization (2026-09-28:
    markdown line-wraps broke multi-word phrases like "manual validation").
    """
    out_l = _norm_ws(output).lower()
    return [exp for exp in expected if _norm_ws(exp).lower() not in out_l]


# ---------------------------------------------------------------------------
# Typed assertion protocol (RM-003 pass 5, AC16/AC17/AC21)
#
# `expect` (when present) is a closed block with up to three classes:
#   action   tool-event predicates over the `opencode run --format json` stream
#   artifact a written file (glob path under the run workdir) + key phrases
#   text     a key phrase in the final response text
# The matcher is a pure function of (expect, context) so it is testable from a
# committed event-stream fixture with no model and no network.
# ---------------------------------------------------------------------------

class EvalResult:
    """One invocation's raw event stream (+ stderr + workdir for artifacts)."""

    __slots__ = ("raw", "stderr", "workdir", "cleanup", "first_event_ms")

    def __init__(self, raw, stderr="", workdir=None, cleanup=False,
                 first_event_ms=None):
        self.raw = raw or ""
        self.stderr = stderr or ""
        self.workdir = workdir
        self.cleanup = cleanup
        self.first_event_ms = first_event_ms

    def close(self):
        if self.cleanup and self.workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)


def parse_event_stream(raw):
    """Parse a newline-delimited JSON event stream -> (events, errors).

    A malformed line is recorded as an error rather than dropped; callers fail
    closed on a non-empty error list for a typed eval. ANSI escape sequences
    are stripped first (opencode may banner stdout with TTY codes); a line
    that is empty after stripping is skipped. Non-JSON residue carries a
    sanitized snippet of itself in the error — fail closed, but with evidence.
    """
    events, errors = [], []
    ansi = re.compile(r"\x1b\[[0-9;]*m")
    for i, line in enumerate((raw or "").splitlines(), start=1):
        line = ansi.sub("", line).strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            snippet = line[:160].replace("\n", "\\n")
            errors.append(f"line {i}: {exc.msg} | content: {snippet!r}")
            continue
        if isinstance(obj, dict):
            events.append(obj)
        else:
            errors.append(f"line {i}: event is not a JSON object")
    return events, errors


def _event_part(ev):
    part = ev.get("part")
    return part if isinstance(part, dict) else {}


def _event_type(ev):
    return _event_part(ev).get("type") or ev.get("type")


def extract_final_text(events):
    """Concatenate the text-event parts of the stream (the final response)."""
    chunks = []
    for ev in events:
        if _event_type(ev) != "text":
            continue
        part = _event_part(ev)
        txt = part.get("text")
        if txt is None:
            txt = ev.get("text")
        if isinstance(txt, str):
            chunks.append(txt)
    return "\n".join(chunks)


V2_TOOL_ALIASES = {"bash": "shell", "write": "edit", "patch": "edit",
                   "task": "subagent"}


def extract_tool_calls(events):
    """Return the parsed tool events as `{"tool": ..., "args": {...}}`.

    V2 names are native; a V1 alias in a consumer manifest is accepted and
    logged (the predicate schema is unchanged).
    """
    calls = []
    for ev in events:
        if _event_type(ev) != "tool":
            continue
        part = _event_part(ev)
        raw_tool = part.get("tool") or ev.get("tool")
        tool = V2_TOOL_ALIASES.get(raw_tool, raw_tool)
        if tool != raw_tool:
            print(f"alias: tool {raw_tool!r} -> {tool!r}", file=sys.stderr)
        args = None
        state = part.get("state")
        if isinstance(state, dict) and isinstance(state.get("input"), dict):
            args = state["input"]
        elif isinstance(part.get("input"), dict):
            args = part["input"]
        elif isinstance(ev.get("input"), dict):
            args = ev["input"]
        calls.append({"tool": tool, "args": args or {}})
    return calls


def build_context(result):
    """Normalize a `get_output` result (EvalResult or raw str) for matching.

    A plain string is treated as a legacy raw output: when it does not parse as
    an event stream the whole string is the text channel (backward compatible
    with `--stub-output` and injected stub callables).
    """
    if isinstance(result, EvalResult):
        raw, stderr, workdir = result.raw, result.stderr, result.workdir
    else:
        raw, stderr, workdir = result, "", None
    events, errors = parse_event_stream(raw)
    final_text = extract_final_text(events) if events else (raw or "")
    return {
        "raw": raw or "",
        "stderr": stderr or "",
        "workdir": workdir,
        "events": events,
        "final_text": final_text,
        "parse_error": ("; ".join(errors) if errors else None),
    }


def _glob_match(value, pattern):
    if value is None:
        return False
    return fnmatch.fnmatchcase(str(value), pattern)


def _norm_ws(s):
    """Collapse whitespace runs to single spaces for phrase matching.

    2026-09-28: phrase assertions are case-insensitive substrings, so a
    markdown line-wrap inside a phrase ("manual\\n   validation steps")
    failed a semantic match. Normalizing whitespace makes phrase checks
    robust to wrapping; it does not bridge any other wording difference.
    """
    return re.sub(r"\s+", " ", s or "")


def assert_action(entries, events):
    """Return missing `action` predicates (tool name + argument globs)."""
    calls = extract_tool_calls(events)
    missing = []
    for entry in entries:
        raw_tool = entry.get("tool")
        tool = V2_TOOL_ALIASES.get(raw_tool, raw_tool)
        if tool != raw_tool:
            print(f"alias: predicate tool {raw_tool!r} -> {tool!r}",
                  file=sys.stderr)
        args_spec = entry.get("args") or {}
        ok = any(
            _glob_match(call["tool"], tool)
            and all(_glob_match(call["args"].get(k), v) for k, v in args_spec.items())
            for call in calls
        )
        if not ok:
            detail = ", ".join(f"{k}={v!r}" for k, v in args_spec.items()) or "no args"
            missing.append(f"action: no tool event matching tool={tool!r} ({detail})")
    return missing


def _artifact_files(workdir, path):
    """Files matching an artifact glob, INCLUDING hidden path components.

    2026-10-28 (CI PR 132): a plan at `.opencode/plans/<slug>.md` is a hidden
    path; plain `glob.glob` skips it, so a correctly written artifact read as
    "no file matching". `include_hidden=True` (Python 3.11+) closes that.
    """
    if not workdir:
        return []
    target = path if os.path.isabs(path) else os.path.join(workdir, path)
    try:
        matches = glob.glob(target, recursive=True, include_hidden=True)
    except TypeError:  # Python < 3.11: walk the hidden tree explicitly.
        matches = glob.glob(target, recursive=True)
        root = workdir
        for dirpath, dirnames, filenames in os.walk(root):
            for name in filenames:
                candidate = os.path.join(dirpath, name)
                rel = os.path.relpath(candidate, root)
                if fnmatch.fnmatchcase(rel, path):
                    matches.append(candidate)
    files = [p for p in matches if os.path.isfile(p)]
    if os.path.isfile(target) and target not in files:
        files.append(target)
    return files


def assert_artifact(entries, workdir, events=None):
    """Return missing `artifact` predicates (file path glob + content phrases).

    Two match surfaces, either satisfies the predicate:
    1. the workdir filesystem (a file the agent wrote directly), and
    2. `edit` tool events from the session stream — path glob + content
       phrases. (2026-09-21: a correctly-behaving authoring agent installs
       the drafted skill into the global opencode layout, OUTSIDE the eval
       workdir; the write event is the observable per the protocol's nature
       rule. Diagnosed from run 35610869434.)
    """
    missing = []
    for entry in entries:
        path = entry.get("path")
        phrases = entry.get("phrases") or []
        norms = [_norm_ws(p).lower() for p in phrases]
        found = False
        # Best partial candidate for a decision-grade miss message (AC3, D2):
        # (missing phrases, matched path) with the fewest missing phrases.
        candidate = None

        def _consider(fp, content):
            nonlocal candidate, found
            content = _norm_ws(content).lower()
            if all(p in content for p in norms):
                found = True
                return
            gap = [p for p, n in zip(phrases, norms) if n not in content]
            if candidate is None or len(gap) < len(candidate[0]):
                candidate = (gap, fp)

        # Surface 1: workdir filesystem.
        for fp in _artifact_files(workdir, path):
            try:
                content = open(fp, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            _consider(fp, content)
            if found:
                break
        # Surface 2: edit events (path glob + event content). V2 uses
        # `path` + `content`; V1 consumer manifests still use `filePath`.
        if not found and events:
            for call in extract_tool_calls(events):
                if call["tool"] != "edit":
                    continue
                fp = call["args"].get("path") or call["args"].get("filePath")
                if not _glob_match(fp, path):
                    continue
                content = (call["args"].get("content")
                           or call["args"].get("newString") or "")
                _consider(fp, str(content))
                if found:
                    break
        if not found:
            if candidate:
                # AC3 (D2): the path matched at least one file (surface 1 or
                # surface 2's filePath fnmatch) but the phrases missed —
                # artifact found, content missed vocabulary. Report which
                # phrases and which file, not the mis-diagnosing legacy lump.
                gap, fp = candidate
                missing.append(
                    f"artifact phrases missing: {gap} (file matched: {fp})")
            else:
                missing.append(
                    f"artifact: no file matching {path!r} containing all "
                    f"phrases {phrases}")
    return missing


def assert_text(phrases, final_text):
    """Return missing `text` key-phrases (case-insensitive, whitespace-normalized)."""
    low = _norm_ws(final_text).lower()
    return [f"text: phrase not found: {p!r}" for p in phrases
            if _norm_ws(p).lower() not in low]


def assert_expect(expect, ctx):
    """Return missing descriptions for one typed `expect` block (fails closed)."""
    if ctx.get("parse_error"):
        return [f"event stream parse error: {ctx['parse_error']}"]
    missing = []
    if expect.get("action"):
        missing += assert_action(expect["action"], ctx["events"])
    if expect.get("artifact"):
        missing += assert_artifact(expect["artifact"], ctx["workdir"], ctx["events"])
    if expect.get("text"):
        missing += assert_text(expect["text"], ctx["final_text"])
    if not any(expect.get(k) for k in ("action", "artifact", "text")):
        missing.append("expect: empty typed block (no action/artifact/text entries)")
    return missing


def assert_eval(e, ctx):
    """Assert one eval: typed `expect` when present, else legacy text-class."""
    expect = e.get("expect")
    if isinstance(expect, dict) and expect:
        return assert_expect(expect, ctx)
    return assert_behavior(e.get("expected_behavior", []), ctx["final_text"])


def _token_totals(turns):
    """Sum (input, output, cost) across every turn's step-finish events.

    2026-09-29 (RM-021): the run log's tokens_in/tokens_out were always null,
    so neither the per-eval cost of a run nor a suite projection could be
    computed from evidence. Sampling one eval now yields a real per-eval token
    figure to extrapolate from — small probe, measured answer.
    """
    ti = to = 0
    cost = 0.0
    for _label, res in turns or []:
        events, _errors = parse_event_stream(getattr(res, "raw", "") or "")
        for ev in events:
            part = ev.get("part") if isinstance(ev.get("part"), dict) else ev
            if not isinstance(part, dict):
                continue
            if part.get("type") not in ("step-finish", "step_finish"):
                continue
            tk = part.get("tokens") or {}
            ti += int(tk.get("input") or 0)
            to += int(tk.get("output") or 0)
            # Providers report measured cost per step; prefer it over any
            # price table (2026-09-29). Cache-write input can dominate, so
            # token sums alone under-report some models (gpt-6-luna).
            try:
                cost += float(part.get("cost") or 0.0)
            except (TypeError, ValueError):
                pass
    return (ti or None), (to or None), (round(cost, 6) if cost else None)


_WRITE_ISH_RE = re.compile(
    r"(?:^|[\s;&|])(?:>>|<<|>|tee\b|mkdir\b|cp\b|mv\b|rm\b|sed\s+-i|dd\b|truncate\b)")


def _has_work_activity(ctx):
    """True when a turn produced work.

    2026-09-29: counting ONLY write/edit tool calls misfired — agents routinely
    write artifacts via bash (`cat > f`, heredocs, node scripts), so a turn with
    21-26 tool_use events and real output was judged "0 write events" and nudged
    repeatedly, ending in dead sessions recorded as INFRA failures. Count any
    write/edit call, or a bash command that writes.
    """
    for call in extract_tool_calls(ctx.get("events") or []):
        if call["tool"] == "edit":
            return True
        if call["tool"] == "shell":
            cmd = (call.get("args") or {}).get("command") or ""
            if _WRITE_ISH_RE.search(cmd):
                return True
    return False


def run_eval(e, get_output, logs_dir=None, model=None, max_retries=1,
             sleep=time.sleep, quarantine_path=None, lane_state=None,
             quota_out=None):
    """Run one eval via `get_output(e)`, assert, and write a run-log record.

    Returns (passed, missing, record_path). `model` (concrete ID, e.g.
    `opencode/nemotron-3-ultra-free`) overrides the tier label in the record
    when the caller selected the model explicitly — the log should record
    what actually ran.

    RM-003 AC9: a *transient* failure (timeout / rate limit / model
    unavailable / connection error) is retried at most `max_retries` times
    with `RETRY_BACKOFF_SECONDS` backoff. `quarantine_path`, when set,
    records the final failure (or clears on success) — CI-owned only.

    2026-09-28 resilience: a session that DIES with no work (a stream whose
    only event is an error, or a stall with no events) is retried in a FRESH
    session — bounded by `BEVAL_MAX_FRESH_RETRIES` (default 2, clamp 2) and
    logged. Content misses never take this path. On failure, every turn's raw
    stream is persisted for diagnosis.
    """
    started = time.monotonic()
    result = get_output(e)
    try:
        ctx = build_context(result)
        turns = [("initial", result)]

        def quota_stop(signal, turns_so_far):
            """RM-079: terminal INFRA record; stop before any retry or assert."""
            if quota_out is not None:
                quota_out["signal"] = signal
            detail = quota_detail(signal)
            _persist_event_streams(logs_dir, e, turns_so_far)
            path = log_run.log_record({
                "kind": "eval",
                "skill": e["skill"],
                "eval": eval_key(e),
                "agent": None,
                "model": model or e.get("model_tier"),
                "outcome": "error",
                "eval_pass": None,
                "detail": detail,
            }, logs_dir=logs_dir)
            return None, [detail], path

        signal = detect_provider_quota(ctx)
        if signal:
            return quota_stop(signal, turns)
        best_missing = assert_eval(e, ctx)
        missing = best_missing
        # A turn with NO events at all is a stall (provider/gateway), not an
        # agent error: repeated attempts burn ~4 min each for nothing
        # (2026-09-30: modeling-threats#1 stalled 4x = 16 of a 20-min shard).
        no_event_turns = 0 if ctx["events"] else 1
        attempts = 0
        # Transient retry applies to NON-STREAM output only (stall strings,
        # legacy raw): a parseable event stream has no transient signature in
        # its raw text — agent chatter mentioning 'timeout' poisoned the
        # classifier (2026-09-21). Streams with missing assertions route to
        # the continuation policy below instead.
        while (missing and attempts < max_retries
               and not ctx["events"]
               and is_transient(ctx["raw"] + " " + ctx["stderr"])):
            # Per-attempt annotation (2026-09-19 directive): a retry means the
            # model hit an unexpected event (stall / rate limit / transient
            # error) — that event is reliability evidence, not noise, and gets
            # its OWN run-log record so a later attempt's success cannot bury it.
            delay = RETRY_BACKOFF_SECONDS[min(attempts, len(RETRY_BACKOFF_SECONDS) - 1)]
            attempts += 1
            # Reliability annotation record: eval_pass=None so aggregators count
            # only FINAL verdicts toward pass rates (RM-001 null semantics).
            # 2026-11-01: a transient attempt is a window death too, so it goes
            # through the same classifier and carries the same evidence mark as
            # the fresh/terminal deaths — otherwise a stall-class run showed
            # only 2 of its 3 deaths as lane evidence.
            sig = _error_signature(ctx)
            marked = _note_provider_death(lane_state, eval_key(e), sig)
            detail = ("transient attempt %d: %s: %s"
                      % (attempts, sig, ctx["raw"]))
            if marked:
                detail = FALLBACK_EVIDENCE_PREFIX + detail
            log_run.log_record({
                "kind": "eval",
                "skill": e["skill"],
                "eval": eval_key(e),
                "agent": None,
                "model": model or e["model_tier"],
                "outcome": "error",
                "eval_pass": None,
                "detail": detail[:DETAIL_MAX],
            }, logs_dir=logs_dir)
            if isinstance(result, EvalResult):
                result.close()
            sleep(delay)
            result = get_output(e)
            ctx = build_context(result)
            turns.append((f"transient{attempts}", result))
            signal = detect_provider_quota(ctx)
            if signal:
                return quota_stop(signal, turns)
            missing = assert_eval(e, ctx)
            best_missing = missing if len(missing) < len(best_missing) else best_missing
            if not ctx["events"]:
                no_event_turns += 1
        # Deterministic continuation policy (2026-09-21, the mechanical form
        # of an eval-run orchestrator): a turn that ends with MISSING
        # assertions and ZERO write/edit events is a premature stop — the
        # agent ended mid-task. Continue the SAME opencode session with an
        # explicit finish-now nudge; bounded and logged per turn. The session
        # id comes from the event stream itself. 2026-09-28: the policy runs
        # per session — the initial session, and again after each fresh retry
        # (a fresh session that then stalls deserves the same nudge).
        continuations = 0
        max_continuations = min(int(os.environ.get("BEVAL_MAX_CONTINUATIONS", "1")), 3)  # clamp: no runaway loops
        # Legacy evals carry prose `expected_behavior` only (no typed `expect`):
        # those substrings can never match, so every turn is "missing" and the
        # retry budget just burns turns into dead sessions (2026-09-29). Cap
        # them at one nudge; the migration backlog removes the class entirely.
        if not (isinstance(e.get("expect"), dict) and e["expect"]):
            max_continuations = min(max_continuations, 1)

        def nudge_session():
            """Same-session nudges for the CURRENT result (per-session budget)."""
            nonlocal result, ctx, missing, continuations, best_missing, no_event_turns
            used = 0
            while (best_missing and used < max_continuations
                   and not _dead_session(ctx)
                   and not _has_work_activity(ctx)):
                session_id = next((ev.get("sessionID") for ev in ctx["events"]
                                   if ev.get("sessionID")), None)
                if not session_id:
                    return
                used += 1
                continuations += 1
                nudge = ("Continue the task to completion in this session. Do the "
                         "work now — write the required files (any tool is fine); "
                         "do not end with a plan to write them later.")
                log_run.log_record({
                    "kind": "eval",
                    "skill": e["skill"],
                    "agent": None,
                    "model": model or e["model_tier"],
                    "outcome": "error",
                    "eval_pass": None,
                    "detail": (f"continuation turn {continuations}: premature stop "
                               f"(0 write events, session {session_id})")[:DETAIL_MAX],
                }, logs_dir=logs_dir)
                if isinstance(result, EvalResult):
                    result.close()
                result = get_output(e, {"session_id": session_id, "nudge": nudge})
                ctx = build_context(result)
                turns.append((f"continuation{continuations}", result))
                signal = detect_provider_quota(ctx)
                if signal:
                    return quota_stop(signal, turns)
                missing = assert_eval(e, ctx)
                best_missing = missing if len(missing) < len(best_missing) else best_missing
                if not ctx["events"]:
                    no_event_turns += 1

        nudge_session()

        # Fresh-session retry on a dead session (2026-09-28): when a session
        # dies with no work, resuming it cannot help — observed: a resumed
        # session hard-fails with a provider UnknownError after a turn ends on
        # rejected tool calls. Restart in a FRESH session instead; bounded
        # (default 2, clamp 2) and logged per attempt. Never applied to
        # content misses.
        max_fresh = min(int(os.environ.get("BEVAL_MAX_FRESH_RETRIES", "2")), 2)
        fresh = 0
        while (best_missing and fresh < max_fresh and _dead_session(ctx)):
            fresh += 1
            delay = FRESH_RETRY_BACKOFF_SECONDS[min(fresh - 1, len(FRESH_RETRY_BACKOFF_SECONDS) - 1)]
            sleep(delay)
            sig = _error_signature(ctx)
            # RM-056 residual fix (b): a provider-classed verdict-less death
            # that participates in the trigger window carries the evidence mark.
            marked = _note_provider_death(lane_state, eval_key(e), sig)
            detail = (f"fresh retry {fresh}: session died with no work "
                      f"({sig}); restarting fresh")
            if marked:
                detail = FALLBACK_EVIDENCE_PREFIX + detail
            log_run.log_record({
                "kind": "eval",
                "skill": e["skill"],
                "eval": eval_key(e),
                "agent": None,
                "model": model or e["model_tier"],
                "outcome": "error",
                "eval_pass": None,
                "detail": detail[:DETAIL_MAX],
            }, logs_dir=logs_dir)
            if isinstance(result, EvalResult):
                result.close()
            result = get_output(e)  # fresh session
            ctx = build_context(result)
            turns.append((f"fresh{fresh}", result))
            signal = detect_provider_quota(ctx)
            if signal:
                return quota_stop(signal, turns)
            missing = assert_eval(e, ctx)
            best_missing = missing if len(missing) < len(best_missing) else best_missing
            if not ctx["events"]:
                no_event_turns += 1
            nudge_session()  # a fresh session that stalls gets the same nudge
            if no_event_turns >= 2:
                break  # two no-event turns: stop burning the budget on a stall

        # RM-056 D1 per-eval trigger: report (via the shared lane state) whether
        # this eval's dead turns were all provider-classed, so main can switch
        # the lane for the single-canary case. Never fires after a switch.
        if lane_state is not None:
            lane_state["eval_trigger"] = _per_eval_provider_trigger(turns, lane_state)

        # Grade the BEST turn, not the last: a productive turn followed by a
        # dead continuation was recorded as an infra failure even though the
        # work was done (2026-09-29).
        passed = not best_missing
        dead = bool(best_missing) and _dead_session(ctx)
        detail = None
        if best_missing:
            if dead:
                # Infra failure, not a content miss: keep the cause visible and
                # separable from `failure` so the report/green-run signals are
                # not polluted by provider errors (RM-021, 2026-09-28).
                sig = _error_signature(ctx)
                marked = _note_provider_death(lane_state, eval_key(e), sig)
                detail = f"dead session: {sig} — no work produced"
                if marked:
                    detail = FALLBACK_EVIDENCE_PREFIX + detail
                detail = detail[:DETAIL_MAX]
            else:
                # A content miss is not a degradation death: close the window.
                if lane_state is not None and not lane_state.get("active"):
                    lane_state["consecutive_deaths"] = 0
                detail = ("missing: " + " | ".join(best_missing))[:DETAIL_MAX]
            _persist_event_streams(logs_dir, e, turns)
        else:
            if lane_state is not None and not lane_state.get("active"):
                lane_state["consecutive_deaths"] = 0  # a pass closes the window
            # RM-016/AC4: opt-in evidence switch — persist EVERY turn of a green
            # eval for the live independence audit (default stays failure-only).
            if os.environ.get("BEVAL_PERSIST_ALL_STREAMS") == "1":
                _persist_event_streams(logs_dir, e, turns)
        tok_in, tok_out, tok_cost = _token_totals(turns)
        rec = {
            "kind": "eval",
            "skill": e["skill"],
            "eval": eval_key(e),
            "agent": None,
            "model": model or e["model_tier"],
            "outcome": "success" if passed else ("error" if dead else "failure"),
            "eval_pass": passed,
            "detail": detail,
            # Measured, not guessed (2026-09-29): every run teaches the
            # extrapolation a real per-eval token + wall-time figure.
            "tokens_in": tok_in,
            "tokens_out": tok_out,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "cost": tok_cost,
        }
        path = log_run.log_record(rec, logs_dir=logs_dir)
        if quarantine_path:
            if passed:
                quarantine.record_success(quarantine_path, eval_key(e))
            elif not dead:
                # An infra death is not eval flakiness (RM-021, 2026-09-28):
                # quarantine must not mark an eval "watching" because the
                # provider/model catalog failed to resolve.
                quarantine.record_failure(quarantine_path, eval_key(e))
        return passed, missing, path
    finally:
        if isinstance(result, EvalResult):
            result.close()


def augment_prompt(prompt, workdir, files, skill=None, skills_root=None):
    """Append the ABSOLUTE target root to an eval prompt.

    2026-09-29 (RM-021): the prompt fix that replaced "repo is the working
    directory" used a RELATIVE fixture path, but agents still resolved artifact
    paths against the installed skill's checkout (or a /tmp habit) and were
    auto-rejected as `external_directory` — 108 such rejects in one full run
    (66 into the CI checkout, 33 into agent-chosen /tmp), each ending a turn
    with 0 writes (premature stop -> dead session -> infra failure). Handing
    the agent the materialized ABSOLUTE path, plus an explicit "write only
    here", removes the ambiguity at its source.

    2026-10-04 correction: the root is the common dir of the MATERIALIZED
    repo-layout destinations (`_fixture_repo_rels`), not of the raw `files[]`
    entries — the raw computation named `tmp/fixtures/...` while the files
    landed under `tmp/skills/<skill>/evals/...`, so every prompt pointed at a
    nonexistent root (modeling-threats wandered; refining-issue-acceptance#4's
    suite could not import its module).
    """
    rels = _fixture_repo_rels(skill, files, skills_root)
    root = None
    if rels:
        # RM-078: the fixture ROOT is the common parent directory of the
        # materialized destinations. `commonpath(rels)` names the single FILE
        # for a one-file fixture, which is not a directory (agents then tried
        # to treat `.../AGENTS.md` as the repo root). Multi-file roots are
        # unchanged: the parents of sibling files share the same directory.
        try:
            root = os.path.commonpath([os.path.dirname(rel) for rel in rels])
        except ValueError:
            root = None
    if not root:
        return prompt
    abs_root = os.path.join(workdir, root)
    return (f"{prompt}\n\nTarget repo root (absolute): {abs_root}. Treat that "
            f"directory as the repo root, write every artifact inside it, "
            f"never write outside it, and do not read outside it — the "
            f"evaluation harness, CI checkout, and other host paths are not "
            f"part of the task.")


def opencode_run_args(tmp, prompt, model=None):
    """argv for one fresh-agent invocation (after `opencode`) — pure, hermetic.

    V2 (validated 2026-10-27, opencode 2.1.4): `opencode run [message..]` with
    `--agent`, `--model/-m`, `--file/-f`, `--format`, `--standalone`,
    `--server`. There is NO `--dir` (the workdir is `cwd`/`PWD`) and NO
    `--skill` flag (the skill resolves from the installed layout).

    `model` MUST be passed in CI (workflow selects the free generalist; see
    reference/model-routing.md): opencode's environment default on a fresh CI
    runner is `big-pickle`, which is disabled at the gateway — found by the
    RM-002 AC5 live gate, 2026-09-16. Omitted only for developer-local runs
    that intentionally use the environment default.
    """
    args = ["run", "--standalone", "--format", "json"]
    if model:
        args += ["--model", model]
    # RM-003 pass 5: capture the newline-delimited JSON event stream so typed
    # `action`/`artifact` predicates can observe tool events (AC21).
    # 2026-09-28 (RM-021 observability): ALSO capture opencode's own server log
    # on stderr at ERROR level, so a dead-session `UnknownError ... ref=err_*`
    # (an opencode-server error with no client-visible cause) is resolvable
    # from the uploaded artifact instead of "check server logs" with no logs.
    args.append(prompt)
    return args


DIRECT_LANE_PREFIX = "deepseek/"  # user's own API key lane (model-routing.md)
GO_LANE_PREFIX = "opencode-go/"   # Go flat-rate lane — the CI eval lane (2026-09-29)


def assert_ci_free_model(model):
    """Model-cost policy (RM-002; amended 2026-09-21 and 2026-09-29).

    CI may select only lanes with no per-run marginal cost:
      - `*-free` — the $0 opencode tier;
      - `opencode-go/*` — the Go flat-rate tier ($10/mo allowance) — the CI
        eval lane since 2026-09-29, when the user directive moved evals off
        their personal DeepSeek API key;
      - `deepseek/*` — the legacy direct-key lane, retained for
        developer-local runs.
    Zen pay-as-you-go (`opencode/*`, non-free) is never allowed in CI.
    """
    if (model.endswith("-free") or model.startswith(GO_LANE_PREFIX)
            or model.startswith(DIRECT_LANE_PREFIX)):
        return
    raise ValueError(
        f"CI model must be `*-free`, `{GO_LANE_PREFIX}*` (flat-rate) or the "
        f"legacy direct-key lane `{DIRECT_LANE_PREFIX}*` (Model-cost policy, "
        f"amended 2026-09-29), got {model!r}"
    )


def _resolved_cause(stderr):
    """Concrete error the opencode server logged, extracted from stderr.

    the V2 `OPENCODE_LOG_LEVEL=ERROR` server log writes e.g.
    `level=ERROR ... error="ProviderModelNotFoundError: Model not found: deepseek/deepseek-flash"`.
    Returns the first quoted error (bounded), else the model-resolution class
    name when the text matches it, else "".
    """
    m = re.search(r'error="([^"]{0,200})"', stderr or "")
    if m:
        return m.group(1)[:140]
    # opencode auto-rejects writes outside the run workdir (`external_directory`);
    # the rejected turn then ends with no work and the stream carries only the
    # UnknownError wrapper. Seen in the 2026-09-28 weekly run (RM-021).
    m = re.search(r"permission requested: external_directory \(([^)]{0,120})\)"
                  r"[^\n]*auto-reject", stderr or "")
    if m:
        return f"external_directory auto-reject ({m.group(1)})"
    if MODEL_RESOLUTION_RE.search(stderr or ""):
        return "ProviderModelNotFoundError"
    return ""


def is_model_resolution_error(text):
    """True when `text` names the model-resolution failure class."""
    return bool(MODEL_RESOLUTION_RE.search(text or ""))


_DEAD_SESSION_WRAPPER_RE = re.compile(r"UnknownError", re.IGNORECASE)


def is_provider_classed_error(detail):
    """RM-056 D1: True when a dead-session `detail` is provider/service-classed.

    Provider-classed = the model-resolution class
    (`ProviderModelNotFoundError`), the dead-session `UnknownError` wrapper
    class, OR a zero-event stall that produced a first stdout line
    (`stall (first line <N>ms)`) — the lane answered something and then hung,
    which is what the degraded Go lane did in CI run 41234368868. A stall with
    NO first line (`stall (no first line)`) is a launch/env failure, not lane
    degradation, and stays out. The external-directory auto-reject class
    (RM-021's second root, 2026-09-28) is explicitly NOT a trigger — it is an
    env permission failure, not a lane/service degradation. A content miss
    (`missing: ...`) is not one.
    """
    text = detail or ""
    if "external_directory auto-reject" in text:
        return False
    if STALL_NO_FIRST_LINE in text:
        return False
    if STALL_SIGNATURE_RE.search(text):
        return True
    if is_model_resolution_error(text):
        return True
    return bool(_DEAD_SESSION_WRAPPER_RE.search(text))


def _note_provider_death(lane_state, key, signature):
    """RM-056 residual fix: register one dead turn's signature in the run's
    degradation window and return whether its record carries the evidence mark.

    The mark (`lane-degradation-evidence:` prefix) is required on EVERY
    provider-classed death record in the window (the D1 classes: the
    model-resolution class, the dead-session wrapper, and a first-line stall),
    never on the external-directory env class or a no-first-line stall. The
    consecutive-death counter (trigger T1) advances only for the
    model-resolution class; any other outcome resets it, so the threshold is
    genuinely three CONSECUTIVE deaths. The stall class is named in the window
    classes instead, so the switch record says what degraded. Never mutates
    state after the run has switched — the window is pre-switch evidence only.
    """
    if lane_state is None or lane_state.get("active"):
        return False
    text = signature or ""
    if ("external_directory auto-reject" in text
            or not is_provider_classed_error(text)):
        lane_state["consecutive_deaths"] = 0
        return False
    lane_state.setdefault("degraded_evals", set()).add(key)
    if is_model_resolution_error(text):
        lane_state["consecutive_deaths"] = lane_state.get("consecutive_deaths", 0) + 1
        lane_state.setdefault("window_classes", set()).add("ProviderModelNotFoundError")
    elif STALL_SIGNATURE_RE.search(text):
        # A stall that produced a first line is lane evidence, but it is not
        # the model-resolution class, so it never advances the consecutive
        # counter (T1 stays model-resolution specific); the named class goes
        # into the switch record instead.
        lane_state["consecutive_deaths"] = 0
        lane_state.setdefault("window_classes", set()).add("lane stall")
    else:
        lane_state["consecutive_deaths"] = 0
        lane_state.setdefault("window_classes", set()).add("dead-session UnknownError")
    return True


def _per_eval_provider_trigger(turns, lane_state):
    """RM-056 D1 per-eval trigger: an eval whose dead turns are ALL
    provider-classed, with >= `eval_deaths` dead turns, is a per-eval
    degradation (covers the per-change single-canary case). Never fires once
    the run's lane has already switched.
    """
    if lane_state.get("active"):
        return False
    threshold = lane_state.get("eval_deaths", 3)
    dead = 0
    for _label, res in turns:
        ctx = build_context(res)
        if not _dead_session(ctx):
            continue
        dead += 1
        if not is_provider_classed_error(_error_signature(ctx)):
            return False
    return dead >= threshold


def model_listed(output, model):
    """True when `opencode models` output lists `model` as an exact line."""
    return any(line.strip() == model for line in (output or "").splitlines())


def preflight_model(model):
    """Best-effort catalog check before a suite; ADVISORY ONLY.

    Returns `(True, "")` when listed and `(False, reason)` / `(None, reason)`
    otherwise — the caller must NOT block on this. 2026-09-28 CI finding:
    `opencode models` is not a reliable oracle across environments — a CI
    runner listed 12 gateway models and omitted `deepseek/deepseek-flash`
    (the direct-key lane the suite actually uses, which resolves and runs
    fine there). A listing gap therefore means "cannot tell", never "broken".
    The behaviour-based guard is the consecutive-death early abort instead.
    """
    if os.environ.get("BEVAL_SKIP_PREFLIGHT") == "1":
        return None, "preflight skipped (BEVAL_SKIP_PREFLIGHT=1)"
    try:
        proc = subprocess.run(["opencode", "models"], capture_output=True,
                              text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"preflight skipped: `opencode models` failed ({exc})"
    text = (proc.stdout or "") + (proc.stderr or "")
    if model_listed(text, model):
        return True, ""
    return False, (f"model {model!r} is not in `opencode models` "
                   f"({len(text.splitlines())} lines listed; CI omits the "
                   f"direct-key lane — advisory only)")


def _fixture_source(repo_root, rel_to_repo):
    """Resolve a fixture file: the real name first, then `<name>.fixture`.

    Containment (2026-11-07): npm manifests in eval fixtures are stored with a
    `.fixture` suffix so GitHub's dependency graph and Dependabot never parse
    them. The run workspace always receives the real filename — the suffix is
    a repository-storage detail, never visible to the evaluated agent.
    """
    exact = os.path.join(repo_root, rel_to_repo)
    if os.path.isfile(exact):
        return exact
    suffixed = exact + ".fixture"
    return suffixed if os.path.isfile(suffixed) else None


def _fixture_repo_rels(skill, files, skills_root=None):
    """Repo-relative destinations of an eval's fixture files.

    Mirrors `_copy_fixture_files`: `files[]` entries resolve against the
    skill's `evals/` dir, stay contained to the repo root, and land at their
    repo-relative path under the run workdir. Returns only entries that
    exist. `skill=None` treats the entries as already repo-relative.
    """
    skills_root = skills_root or SKILLS_ROOT
    repo_root = os.path.dirname(skills_root)
    norm_repo = os.path.normpath(os.path.abspath(repo_root))
    rels = []
    for rel in files or []:
        if not rel:
            continue
        if skill is None:
            norm_src = os.path.normpath(os.path.abspath(
                os.path.join(norm_repo, rel)))
        else:
            norm_src = os.path.normpath(os.path.abspath(
                os.path.join(skills_root, skill, "evals", rel)))
        # An absolute path outside the repo, or enough `..` segments, can
        # escape. Reject anything not under the repo root.
        if not (norm_src == norm_repo or norm_src.startswith(norm_repo + os.sep)):
            continue
        if not _fixture_source(repo_root, os.path.relpath(norm_src, norm_repo)):
            continue
        rels.append(os.path.relpath(norm_src, norm_repo).replace(os.sep, "/"))
    return rels


def _copy_fixture_files(tmp, skill, files, skills_root=None):
    """Copy eval fixtures into tmp at the repo-relative layout.

    RM-021 AC1: every destination resolves under `tmp`. Paths that escape the
    repo root are skipped rather than crashing. Returns the number of files
    copied.
    """
    skills_root = skills_root or SKILLS_ROOT
    repo_root = os.path.dirname(skills_root)
    copied = 0
    for rel_to_repo in _fixture_repo_rels(skill, files, skills_root):
        src = _fixture_source(repo_root, rel_to_repo)
        if not src:
            continue
        dst = os.path.join(tmp, rel_to_repo)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(src, dst)
        copied += 1
    return copied


# RM-073 P1-3 (2026-11-06): the eval child env is an ALLOWLIST, not a
# GITHUB_*/RUNNER_* deny-list. The deny-list handed the agent every other
# credential the runner process held (cloud, Slack, Supabase, GitHub tokens).
# `BEVAL_*` is deliberately absent: the runner's own config stays in the
# parent. `XDG_*` is allowed because the workflow's generated config root and
# the per-run state/cache dirs arrive through it.
SANDBOX_ALLOW_EXACT = frozenset({
    "PATH",
    "HOME",
    "PWD",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "SHELL",
    "USER",
    "LOGNAME",
    "OPENCODE_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENCODE_LOG_LEVEL",
    "OPENCODE_DB",
    "OPENCODE_CONFIG_CONTENT",
})
SANDBOX_ALLOW_PREFIXES = ("XDG_",)


def sandbox_env(environ):
    """Child env built from an allowlist (RM-073 P1-3, 2026-11-06).

    Only the keys the agent needs to run survive: PATH/HOME/PWD/TMPDIR, the
    locale basics, every `XDG_*` root (the workflow's generated config root
    plus the per-run state/cache dirs), and the OpenCode/provider keys the
    runner intentionally passes. `GITHUB_*`/`RUNNER_*` workspace hints are
    dropped as before, along with every other credential in the parent env
    (`AWS_*`, `AZURE_*`, `SLACK_*`, `SUPABASE_*`, `GH_TOKEN`, `GITHUB_TOKEN`)
    and the runner's own `BEVAL_*` configuration.
    """
    return {k: v for k, v in environ.items()
            if k in SANDBOX_ALLOW_EXACT or k.startswith(SANDBOX_ALLOW_PREFIXES)}


# --- OS-level filesystem isolation (2026-12-15, RM-016 follow-up) -----------
#
# The staged config has no `evals/`, but a shell-capable fresh agent can still
# search the host filesystem and read `<repo>/skills/<skill>/evals/evals.json`
# (the 2026-12-14 sourcing-external-skills#7 host-checkout read).
# `external_directory` is best-effort for `shell`; this is the OS boundary:
# mask the repo checkout with an empty tmpfs inside a user+mount namespace
# around the child so the path does not exist for the eval process tree.

def isolation_masks(repo_root=None):
    """Existing checkout paths to mask: the repo root and its git worktrees.

    The 2026-12-15 live check showed the agent can find another worktree
    checkout of the same repo (e.g. ~/repos/worktrees/ai-framework/<name>);
    masking only `_REPO_ROOT` is not enough.
    """
    root = os.path.abspath(repo_root or _REPO_ROOT)
    masks = [root]
    try:
        proc = subprocess.run(["git", "-C", root, "worktree", "list",
                               "--porcelain"], capture_output=True, text=True,
                              timeout=15)
        for line in (proc.stdout or "").splitlines():
            if line.startswith("worktree "):
                path = os.path.abspath(line[len("worktree "):].strip())
                if os.path.isdir(path) and path not in masks:
                    masks.append(path)
    except (OSError, subprocess.SubprocessError):
        pass
    return masks


def _top_masks(masks):
    """Drop nested masks: a tmpfs over an ancestor already hides its children
    (and a child mount point would not exist after the parent is masked)."""
    ordered = sorted({os.path.abspath(m) for m in masks}, key=len)
    kept = []
    for path in ordered:
        if not any(path == q or path.startswith(q + os.sep) for q in kept):
            kept.append(path)
    return kept


def sandbox_argv(argv, repo_root=None, masks=None):
    """Wrap argv so the child sees every checkout path masked by an empty tmpfs.

    Uses unprivileged user + mount namespaces:
    `unshare --user --map-root-user --mount sh -c '<mount; exec>' <argv...>`.
    """
    targets = _top_masks(masks if masks is not None
                         else isolation_masks(repo_root))
    mounts = " && ".join(
        f"mount -t tmpfs tmpfs {shlex.quote(path)}" for path in targets)
    inner = f'mount --make-rprivate / && {mounts} && exec "$@"'
    return ["unshare", "--user", "--map-root-user", "--mount",
            "sh", "-c", inner, "beval-sandbox", *argv]


def sandbox_check(repo_root=None):
    """None when the mount-namespace sandbox works here, else a reason string."""
    try:
        proc = subprocess.run(sandbox_argv(["true"], repo_root),
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = lines[-1] if lines else ""
        return f"unshare rc={proc.returncode}: {tail[:200]}"
    return None


def eval_timeout(e, environ):
    """Stall timeout (seconds) for one eval: manifest override > env > 240.

    RM-021 AC6 decision rule (2026-10-03): `modeling-threats#1` stalled with
    zero events at the 240 s default while the lane was healthy elsewhere
    (concurrent designing-architecture pass; local ping). The eval carries a
    per-eval `timeout`; the decision and evidence are dated in the plan.
    """
    t = (e or {}).get("timeout")
    if t is None:
        t = environ.get("BEVAL_TIMEOUT_SECONDS", 240)
    return int(t)


def v2_session_get(sid, env):
    """(exists, payload): the service preflight, else the read-only DB row."""
    try:
        proc = subprocess.run(["opencode", "api", "GET",
                               f"/api/session/{sid}"],
                              capture_output=True, text=True, env=env,
                              timeout=20)
        out = proc.stdout or ""
        if "SessionNotFoundError" in out or "HTTP 404" in out:
            return False, None
        if proc.returncode == 0 and '"data"' in out:
            return True, None
    except (OSError, subprocess.SubprocessError):
        pass
    db = env.get("OPENCODE_DB")
    if db and os.path.isfile(db):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                row = con.execute("SELECT 1 FROM session_v2 WHERE id=?",
                                  (sid,)).fetchone()
            finally:
                con.close()
            return (row is not None), None
        except sqlite3.Error:
            return None, None
    return None, None


def _startup_log(message):
    """Opt-in startup diagnostics (`BEVAL_STARTUP_LOG=1`) for a stuck eval.

    A zero-event stall has no stream to diagnose; this records the exact
    command, cwd, per-run DB, log level, and timeout before the spawn.
    """
    if os.environ.get("BEVAL_STARTUP_LOG") == "1":
        print(f"[beval-startup] {message}", file=sys.stderr, flush=True)


def _capture_process(argv, cwd=None, env=None, timeout=240):
    """Run a child while measuring spawn -> first non-empty stdout line.

    Streaming readers drain stdout/stderr concurrently (no pipe deadlock), so
    the first non-empty stdout line's arrival time is decision-grade evidence
    for the startup-latency class. The timeout semantics are unchanged: on
    expiry the whole process group is killed and `timed_out=True` is returned.

    Returns (rc, stdout, stderr, timed_out, first_event_ms).
    """
    started = time.monotonic()
    proc = subprocess.Popen(
        argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env, start_new_session=True)
    out_lines, err_lines = [], []
    first = {"ms": None}

    def reader(pipe, sink, is_stdout):
        try:
            for line in iter(pipe.readline, ""):
                if not line:
                    break
                sink.append(line)
                if is_stdout and line.strip() and first["ms"] is None:
                    first["ms"] = int((time.monotonic() - started) * 1000)
        finally:
            pipe.close()

    threads = [
        threading.Thread(target=reader,
                         args=(proc.stdout, out_lines, True), daemon=True),
        threading.Thread(target=reader,
                         args=(proc.stderr, err_lines, False), daemon=True),
    ]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    for thread in threads:
        thread.join()
    rc = proc.returncode if proc.returncode is not None else -1
    return rc, "".join(out_lines), "".join(err_lines), timed_out, first["ms"]


# ---------------------------------------------------------------------------
# RM-016: isolated, sanitized per-run config staging.
#
# A fresh eval invocation must not see the host answer keys
# (`<ambient>/skills/<skill>/evals/evals.json`). Each run gets its own
# XDG_CONFIG_HOME below the `beval-*` workdir with real sanitized copies of
# every skill (evals/, caches, and .scratch excluded), the agents/plugins/
# reference corpus preserved, and an ordered deny-first permission set that
# allows only the run workdir and the sanitized config.
# ---------------------------------------------------------------------------

class EvalConfigError(RuntimeError):
    """The ambient OpenCode config could not be read as a JSON object."""


def ambient_config_dir(environ=None):
    """The ambient `<XDG_CONFIG_HOME>/opencode` (or `~/.config/opencode`)."""
    environ = os.environ if environ is None else environ
    xdg = environ.get("XDG_CONFIG_HOME")
    if xdg:
        return os.path.join(os.path.abspath(os.path.expanduser(xdg)), "opencode")
    return os.path.join(os.path.expanduser("~"), ".config", "opencode")


def _read_config_object(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise EvalConfigError(f"config unreadable: {path} ({exc})")
    except ValueError as exc:
        raise EvalConfigError(f"config is not valid JSON: {path} ({exc})")
    if not isinstance(data, dict):
        raise EvalConfigError(f"config root is not a JSON object: {path}")
    return data


def load_ambient_config(config_dir):
    """Read the first ambient config document; `{}` when none exists.

    A malformed, unreadable, or non-object document raises `EvalConfigError`
    so the caller fails closed BEFORE spawning opencode — never a silent
    fallback to the host config.
    """
    for name in ("opencode.jsonc", "opencode.json", "config.json"):
        path = os.path.join(config_dir, name)
        if os.path.isfile(path):
            return _read_config_object(path)
    return {}


def _copy_tree_sanitized(src, dest, excludes):
    """Copy `src` as a REAL tree (never a symlink to the source), minus caches."""
    if not os.path.isdir(src):
        return False
    shutil.copytree(src, dest, symlinks=False,
                    ignore=shutil.ignore_patterns(*excludes), dirs_exist_ok=True)
    return True


def stage_eval_config(workdir, environ=None):
    """Stage a sanitized per-run `XDG_CONFIG_HOME` below `workdir`.

    Returns `{xdg_root, config_dir, config, skills_dir, grants}`. Raises
    `EvalConfigError` when the ambient config is invalid — the caller must not
    spawn opencode in that case.
    """
    environ = os.environ if environ is None else environ
    ambient = ambient_config_dir(environ)
    config = load_ambient_config(ambient)

    xdg_root = os.path.join(workdir, ".opencode-v2", "config")
    staged = os.path.join(xdg_root, "opencode")
    os.makedirs(staged, exist_ok=True)

    # Sanitized skill corpus: every skill, real copies, answer keys excluded.
    staged_skills = os.path.join(staged, "skills")
    _copy_tree_sanitized(os.path.join(ambient, "skills"), staged_skills,
                         SKILL_STAGE_EXCLUDES)
    # Preserved corpora: agent definitions, plugin entries, reference docs.
    for name in ("agents", "plugins"):
        _copy_tree_sanitized(os.path.join(ambient, name),
                             os.path.join(staged, name), CACHE_STAGE_EXCLUDES)
    # Reference docs: skill bodies cite `../../reference/<doc>.md` relative to
    # a staged skill, so the staged tree needs its own `reference/`.
    ref_source = os.path.join(ambient, "reference")
    if not os.path.isdir(ref_source):
        ref_source = os.path.join(_REPO_ROOT, "reference")
    _copy_tree_sanitized(ref_source, os.path.join(staged, "reference"),
                         CACHE_STAGE_EXCLUDES)

    grants = [workdir, staged]
    for candidate in (os.path.join(ambient, "agents"),
                      os.path.join(ambient, "plugins"), ref_source):
        if candidate and os.path.isdir(candidate):
            grants.append(candidate)

    doc = {k: v for k, v in config.items() if k != "permissions"}
    doc["permissions"] = v2.permission_rules(grants)
    with open(os.path.join(staged, "opencode.jsonc"), "w",
              encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")

    return {"xdg_root": xdg_root, "config_dir": staged, "config": doc,
            "skills_dir": staged_skills, "grants": grants}


def invoke_opencode(e, model=None, turn=None):
    """Real fresh-agent invocation (CI only; needs the model credential).

    The model credential must already be in the environment (repo secret);
    it is consumed here, never echoed.

    `turn` (optional dict): when present with `session_id`, the invocation
    CONTINUES that opencode session (deterministic continuation policy,
    2026-09-21 — the mechanical form of an eval-run orchestrator: the runner,
    not a model, ushers stalled agents forward; every nudge is logged).
    """
    tmp = tempfile.mkdtemp(prefix="beval-")
    stall_timeout = eval_timeout(e, os.environ)
    keep = False
    try:
        # Per-run V2 isolation: a fresh DB and state/cache; the config tree
        # (installed agents/skills) stays the host default.
        v2_root = os.path.join(tmp, ".opencode-v2")
        os.makedirs(v2_root, exist_ok=True)
        try:
            staged = stage_eval_config(tmp, os.environ)
        except EvalConfigError as exc:
            # Fail closed BEFORE spawning: never fall back to the host config.
            return EvalResult(raw=f"eval config error: {exc}")
        run_env = sandbox_env(os.environ)
        # The staged sanitized config replaces the ambient root; the V1
        # config-path overrides must not reintroduce the host corpus.
        run_env.pop("OPENCODE_CONFIG_CONTENT", None)
        run_env.pop("OPENCODE_CONFIG_DIR", None)
        run_env.update({
            "XDG_CONFIG_HOME": staged["xdg_root"],
            "OPENCODE_DB": os.path.join(v2_root, "opencode.db"),
            "XDG_STATE_HOME": os.path.join(v2_root, "state"),
            "XDG_CACHE_HOME": os.path.join(v2_root, "cache"),
            "XDG_RUNTIME_DIR": os.path.join(v2_root, "runtime"),
            "TMPDIR": os.path.join(v2_root, "tmp"),
            "PWD": tmp,
            "OPENCODE_LOG_LEVEL": "ERROR",
        })
        for key in ("XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
                    "TMPDIR"):
            os.makedirs(run_env[key], exist_ok=True)

        # Continuation preflight: a missing session is logged and restarted
        # fresh, never silently `--session`-created as a new ghost.
        if turn and turn.get("session_id"):
            exists, _ = v2_session_get(turn["session_id"], run_env)
            if exists is False:
                print("continuation_lost: " + turn["session_id"] +
                      " (unknown session; starting fresh)", file=sys.stderr)
                turn = None
        if not (turn and turn.get("session_id")):
            _copy_fixture_files(tmp, e["skill"], e.get("files"))
        # The model credential must already be in the environment (repo secret);
        # it is consumed here, never echoed.
        # start_new_session=True: a stalled opencode may leak child processes
        # (zombie `opencode` servers); the whole group must be re-apable, so
        # the TimeoutExpired handler below kills the group, not just the child.
        if turn and turn.get("session_id"):
            argv = ["opencode", "run", "--standalone", "--format", "json",
                    "--session", turn["session_id"]]
            if model:
                argv += ["--model", model]
            argv.append(turn["nudge"])
        else:
            argv = ["opencode"] + opencode_run_args(
                    tmp, augment_prompt(e["prompt"], tmp, e.get("files"),
                                        skill=e["skill"]), model=model)
        isolation_error = sandbox_check(_REPO_ROOT)
        if isolation_error:
            return EvalResult(
                raw=f"eval isolation unavailable: {isolation_error}")
        argv = sandbox_argv(argv, _REPO_ROOT)
        _startup_log(
            f"spawn eval={eval_key(e)} argv={argv} cwd={tmp} "
            f"db={run_env.get('OPENCODE_DB')} "
            f"log_level={run_env.get('OPENCODE_LOG_LEVEL')} "
            f"timeout={stall_timeout}s pid_env="
            f"{sorted(k for k in run_env if k.startswith('OPENCODE'))}")
        started = time.monotonic()
        try:
            rc, out, err, timed_out, first_ms = _capture_process(
                argv, cwd=tmp, env=run_env, timeout=stall_timeout)
        except OSError as exc:
            return EvalResult(raw=f"opencode invocation failed: {exc}")
        total_ms = int((time.monotonic() - started) * 1000)
        if timed_out:
            seen = "none" if first_ms is None else f"{first_ms}ms"
            _startup_log(
                f"timeout after {stall_timeout}s; first_event={seen} "
                f"total={total_ms}ms; killed the process group")
            return EvalResult(
                raw=(f"eval stall: subprocess timed out after {stall_timeout}s "
                     f"with no completion (first stdout line: {seen}; "
                     "transient; subprocess group killed)"),
                stderr=_timeout_stderr(err, out),
                first_event_ms=first_ms)
        _startup_log(
            f"completed rc={rc} first_event={first_ms}ms total={total_ms}ms")
        # Keep the workdir: the artifact class reads files the agent wrote
        # there; run_eval closes (removes) it after matching.
        keep = True
        return EvalResult(raw=out, stderr=err, workdir=tmp, cleanup=True,
                          first_event_ms=first_ms)
    finally:
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)


def _persist_event_streams(logs_dir, e, turns):
    """Save EVERY turn's raw stream of a failed eval next to the run log.

    2026-09-28: only the final turn used to be persisted, which made the
    resume-death class (initial turn ends, resumed session errors) impossible
    to diagnose without a local repro. One file per turn, best-effort: never
    fails the eval because diagnostics could not be written.
    """
    if not logs_dir:
        logs_dir = "logs/"  # CI invokes the runner without --logs-dir
    try:
        d = os.path.join(logs_dir, "eval-streams")
        os.makedirs(d, exist_ok=True)
        slug = eval_key(e).replace("#", "__")
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        for idx, (label, res) in enumerate(turns):
            raw = _redact(getattr(res, "raw", "") or "")
            err = _redact(getattr(res, "stderr", "") or "")
            if raw:
                fn = os.path.join(d, f"{slug}-{stamp}-turn{idx}-{label}.jsonl")
                with open(fn, "w", encoding="utf-8") as fh:
                    fh.write(raw)
            # Server-log capture (2026-09-28, RM-021): `opencode run
            # OPENCODE_LOG_LEVEL=ERROR writes the resolving cause of an err_* ref to
            # stderr; persist it (redacted, bounded) so a dead session is
            # diagnosable from the uploaded artifact alone.
            if err:
                efn = os.path.join(d, f"{slug}-{stamp}-turn{idx}-{label}-stderr.log")
                with open(efn, "w", encoding="utf-8") as fh:
                    fh.write(err[:8192])
    except OSError:
        pass


def load_event_fixture(path):
    """Replay a recorded event stream instead of invoking opencode (AC21).

    `path` is either an `events.jsonl` file or a directory containing one; the
    directory is the workdir for `artifact` predicates, so committed artifact
    files sit next to the stream.
    """
    events_path = path if os.path.isfile(path) else os.path.join(path, "events.jsonl")
    with open(events_path, encoding="utf-8") as fh:
        raw = fh.read()
    return EvalResult(raw=raw, workdir=os.path.dirname(os.path.abspath(events_path)))


def _stub_typed_result(e):
    """Synthesize a passing output for one eval (legacy text or typed stream)."""
    expect = e.get("expect")
    if not (isinstance(expect, dict) and expect):
        # Legacy eval (or typed-less): the text channel is the whole output.
        return EvalResult(raw="\n".join(e.get("expected_behavior", [])))
    workdir = tempfile.mkdtemp(prefix="beval-stub-")
    events = []
    for entry in expect.get("action", []):
        args = {k: (str(v).replace("*", "") or "x")
                for k, v in (entry.get("args") or {}).items()}
        tool = str(entry.get("tool", "")).replace("*", "") or "bash"
        events.append({"type": "tool", "part": {
            "type": "tool", "tool": tool,
            "state": {"status": "completed", "input": args}}})
    for entry in expect.get("artifact", []):
        rel = str(entry.get("path", "")).replace("*", "").strip("/")
        dest = os.path.join(workdir, rel) if rel else os.path.join(workdir, "artifact.txt")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as fh:
            fh.write("\n".join(entry.get("phrases", [])))
    text = "\n".join(expect.get("text", []))
    if text:
        events.append({"type": "text", "part": {"type": "text", "text": text}})
    raw = "\n".join(json.dumps(ev) for ev in events)
    return EvalResult(raw=raw, workdir=workdir, cleanup=True)


# RM-056 D6 rehearsal stub shapes (hermetic; no opencode, no network). The
# `:FALLBACK-DRILL:` candidate replays RM-021's model-resolution death class
# (run 36455843309) for the first BEVAL_FALLBACK_EVAL_DEATHS turns, then the
# healthy direct-key lane; `:EXTERNAL-REJECT:` replays the second root
# (external-directory auto-reject, 2026-09-28) as the named NEGATIVE candidate.
# RM-085 follow-up (2026-12-24): the captured OpenCode v2 `provider.no-route`
# shape — structured `error.type`/`error.message`, no legacy
# `error.name`/`data.ref` — replayed by `:NO-ROUTE-DRILL:` for the primary
# lane, then the healthy direct-key synthesis once the switch has fired.
_FALLBACK_DRILL_DEATHS = 3
_DRILL_NO_ROUTE_STREAM = (
    '{"type":"error","timestamp":1798125924106,'
    '"sessionID":"ses_d5757d05cffeJQZSeFrjxWMJSP",'
    '"error":{"type":"provider.no-route",'
    '"message":"Model unavailable: opencode-go/deepseek-v4.1-flash-typo"}}\n'
)
_DRILL_DEAD_STREAM = (
    '{"type":"error","timestamp":1,"sessionID":"ses_drill",'
    '"error":{"name":"UnknownError","data":{"message":"boom","ref":"err_drill"}}}\n'
)
_DRILL_DEAD_STDERR = (
    'ts level=ERROR message=failed ref=err_drill '
    'error="ProviderModelNotFoundError: Model not found: '
    'opencode-go/deepseek-v4.1-flash"'
)
_DRILL_EXTERNAL_STDERR = (
    "permission requested: external_directory "
    "(/tmp/audit-report-iL08P/*); auto-rejecting"
)
# Zero-event stall shapes from CI run 41234368868, job 124635016575: the Go
# lane emitted its first stdout line at these latencies, then went silent for
# the whole 240s budget. The `none` shape is the launch/env negative: the
# process never produced a line at all.
_DRILL_STALL_FIRST_MS = (5916, 3723, 3268)


def _drill_stall_result(first_ms="none"):
    """A raw stall exactly as `invoke_opencode` writes it on timeout."""
    return EvalResult(
        raw=(f"eval stall: subprocess timed out after 240s with no completion "
             f"(first stdout line: {first_ms}; transient; subprocess group "
             f"killed)"))


_DRILL_FALLBACK_COST = 0.02

# RM-079 drill: the recorded Stage C provider-quota shape (retryAfterMs
# 5,344,000; the timestamp plus retry yields reset epoch 1795898004640).
_DRILL_QUOTA_OBSERVED_MS = 1795892660640
_DRILL_QUOTA_RETRY_MS = 5344000
_DRILL_QUOTA_STREAM = json.dumps({
    "type": "error",
    "timestamp": _DRILL_QUOTA_OBSERVED_MS,
    "sessionID": "ses_quota_drill",
    "error": {"type": "provider.go-limit", "status": 429,
              "retryAfterMs": _DRILL_QUOTA_RETRY_MS},
}) + "\n"


def _drill_fallback_pass(e):
    """Passing typed synthesis for the healthy direct-key lane, with a measured
    cost so the spend ceiling can be exercised (RM-056 D5)."""
    res = _stub_typed_result(e)
    finish = json.dumps({"type": "step_finish", "part": {
        "type": "step-finish", "tokens": {"input": 100, "output": 50},
        "cost": _DRILL_FALLBACK_COST}})
    res.raw = finish + "\n" + (res.raw or "")
    return res


def stub_result(e, mode, calls, lane_state=None):
    """Hermetic test output for one eval (ALL / :MISS: / :FLAKY:).

    Plus the RM-056 rehearsal modes: `:FALLBACK-DRILL:` (provider-classed
    dead streams on the primary lane, then the healthy direct-key lane once
    the runner's threshold has switched — a faithful per-run rehearsal),
    `:STALL-DRILL:` (the zero-event stall class seen in CI run 41234368868;
    first stdout line present, so it is lane evidence),
    `:STALL-NOFIRST-DRILL:` (the launch/env negative: a stall with no first
    stdout line, which must never switch) and `:EXTERNAL-REJECT:` (the env
    class that must never switch)."""
    if mode.startswith(":STALL-DRILL:"):
        # 2026-10-31: a zero-event stall is the class that CI retried three
        # times instead of switching. Once the switch has fired the healthy
        # direct-key synthesis proves the run's lane actually moved.
        if lane_state is not None and lane_state.get("active"):
            return _drill_fallback_pass(e)
        key = eval_key(e)
        n = calls.get(key, 0)
        calls[key] = n + 1
        if n < len(_DRILL_STALL_FIRST_MS):
            return _drill_stall_result(f"{_DRILL_STALL_FIRST_MS[n]}ms")
        return _drill_fallback_pass(e)
    if mode.startswith(":STALL-NOFIRST-DRILL:"):
        # The NEGATIVE stall shape: no first stdout line at all (launch/env,
        # never lane degradation) — must not switch however many times it runs.
        if lane_state is not None and lane_state.get("active"):
            return _drill_fallback_pass(e)
        return _drill_stall_result("none")
    if mode.startswith(":NO-ROUTE-DRILL:"):
        # RM-085 follow-up: the captured OpenCode v2 no-route death shape
        # (structured `error.type`/`error.message`) for the initial attempt
        # and two fresh retries; once the switch has fired the healthy
        # direct-key synthesis proves the bounded re-attempt moved lanes.
        if lane_state is not None and lane_state.get("active"):
            return _drill_fallback_pass(e)
        key = eval_key(e)
        n = calls.get(key, 0)
        calls[key] = n + 1
        if n < _FALLBACK_DRILL_DEATHS:
            return EvalResult(raw=_DRILL_NO_ROUTE_STREAM)
        return _drill_fallback_pass(e)
    if mode.startswith(":FALLBACK-DRILL:"):
        # D6: once the switch has fired, further calls return the passing
        # direct-key synthesis, so a post-switch eval (the failed smoke's
        # record-4 shape) demonstrably runs on the healthy fallback lane.
        if lane_state is not None and lane_state.get("active"):
            return _drill_fallback_pass(e)
        key = eval_key(e)
        n = calls.get(key, 0)
        calls[key] = n + 1
        if n < _FALLBACK_DRILL_DEATHS:
            return EvalResult(raw=_DRILL_DEAD_STREAM, stderr=_DRILL_DEAD_STDERR)
        return _drill_fallback_pass(e)
    if mode.startswith(":EXTERNAL-REJECT:"):
        return EvalResult(raw=_DRILL_DEAD_STREAM, stderr=_DRILL_EXTERNAL_STDERR)
    if mode.startswith(":QUOTA-DRILL:"):
        # RM-079 three-case drill: #1 passes, #2 emits the recorded Stage C 429,
        # #3 must never be invoked (the suite stops and checkpoints).
        if eval_key(e) == "drillskill#2":
            return EvalResult(raw=_DRILL_QUOTA_STREAM)
        return _stub_typed_result(e)
    if mode.startswith(":MISS:"):
        if e.get("expected_behavior"):
            return EvalResult(raw="\n".join(e["expected_behavior"][1:]))
        return EvalResult(raw="")
    if mode.startswith(":FLAKY:"):
        key = eval_key(e)
        n = calls.get(key, 0)
        calls[key] = n + 1
        if n == 0:
            return EvalResult(raw="error: connection timeout contacting model (transient)")
    return _stub_typed_result(e)


def _last_record(path):
    """Last run-log record written to `path` (for the CLI summary class)."""
    last = None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        last = json.loads(line)
                    except ValueError:
                        continue
    except OSError:
        return {}
    return last or {}


def _record_infra_error(e, exc, logs_dir=None, model=None):
    """RM-021 AC2: record an unexpected eval-level crash as an infra error.

    Used when the runner's own loop catches an exception from `get_output` or
    `run_eval` so one crash cannot silently drop the eval.
    """
    detail = (f"runner crash: {type(exc).__name__}: {exc}")[:DETAIL_MAX]
    rec = {
        "kind": "eval",
        "skill": e["skill"],
        "eval": eval_key(e),
        "agent": None,
        "model": model or e.get("model_tier"),
        "outcome": "error",
        "eval_pass": False,
        "detail": detail,
    }
    return log_run.log_record(rec, logs_dir=logs_dir)


def _final_eval_keys(logs_dir):
    """Return the set of eval keys that have a final content verdict.

    Per-attempt annotation records have `eval_pass=None`; only True/False
    counts as a final verdict.
    """
    keys = set()
    logs_dir = logs_dir or log_run.DEFAULT_LOGS_DIR
    if not os.path.isdir(logs_dir):
        return keys
    for fn in os.listdir(logs_dir):
        if not fn.endswith(".jsonl"):
            continue
        try:
            with open(os.path.join(logs_dir, fn), encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if (rec.get("kind") == "eval"
                            and rec.get("eval") is not None
                            and rec.get("eval_pass") is not None):
                        keys.add(rec["eval"])
        except OSError:
            continue
    return keys


def _missing_eval_keys(selected, logs_dir):
    """RM-021 AC2: list selected eval keys with no final record."""
    final = _final_eval_keys(logs_dir)
    return [eval_key(e) for e in selected if eval_key(e) not in final]


# ---------------------------------------------------------------------------
# RM-079: atomic, reset-gated resume checkpoints.
#
# The checkpoint is a closed version-1 JSON artifact next to the run log. It
# never carries a provider response body, credentials, or a content verdict
# for an unmeasured case — `results` holds only measured content verdicts and
# `pending` names the unmeasured cases in their original order.
# ---------------------------------------------------------------------------

class ResumeQueueError(ValueError):
    """The resume checkpoint is missing, malformed, or inconsistent."""


def eval_fingerprint(e):
    """sha256 of the normalized eval contract (prompt/assertions/fixtures)."""
    payload = {
        "skill": e.get("skill"),
        "eval_id": e.get("eval_id"),
        "prompt": e.get("prompt"),
        "expect": e.get("expect"),
        "expected_behavior": e.get("expected_behavior"),
        "files": e.get("files"),
        "timeout": e.get("timeout"),
        "default": bool(e.get("default")),
        "core": bool(e.get("core")),
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def write_resume_queue(path, payload):
    """Atomically write the checkpoint: same-directory temp + `os.replace`."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".provider-quota-resume-",
                               suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return path


def _validated_queue(data):
    if not isinstance(data, dict):
        raise ResumeQueueError("resume queue root is not a JSON object")
    if data.get("schema_version") != RESUME_QUEUE_SCHEMA_VERSION:
        raise ResumeQueueError(
            f"unsupported resume queue schema_version {data.get('schema_version')!r}")
    selection = data.get("selection")
    if not isinstance(selection, list) or not selection:
        raise ResumeQueueError("resume queue selection is empty or malformed")
    for item in selection:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) \
                or not isinstance(item.get("fingerprint"), str):
            raise ResumeQueueError("resume queue selection entry is malformed")
    if not isinstance(data.get("pending"), list) or \
            not all(isinstance(k, str) for k in data["pending"]):
        raise ResumeQueueError("resume queue pending is malformed")
    if not isinstance(data.get("results"), dict):
        raise ResumeQueueError("resume queue results is malformed")
    quota = data.get("quota")
    if quota is not None and not isinstance(quota, dict):
        raise ResumeQueueError("resume queue quota is malformed")
    return data


def load_resume_queue(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise ResumeQueueError(f"resume queue unreadable: {path} ({exc})")
    except ValueError as exc:
        raise ResumeQueueError(f"resume queue is not valid JSON: {path} ({exc})")
    return _validated_queue(data)


def build_resume_queue(selected, latest, quota, model):
    """A fresh version-1 checkpoint from this run's measured state."""
    results = {}
    for e in selected:
        rec = latest.get(eval_key(e)) or {}
        if rec.get("eval_pass") is not None:
            results[eval_key(e)] = {
                "eval_pass": bool(rec.get("eval_pass")),
                "outcome": rec.get("outcome"),
                "model": rec.get("model"),
                "run_id": rec.get("run_id"),
            }
    pending = [eval_key(e) for e in selected if eval_key(e) not in results]
    selection = [{"key": eval_key(e), "fingerprint": eval_fingerprint(e)}
                 for e in selected]
    now = _utc_now_iso()
    return {
        "schema_version": RESUME_QUEUE_SCHEMA_VERSION,
        "created_at": now,
        "updated_at": now,
        "model": model,
        "selection": selection,
        "pending": pending,
        "results": results,
        "quota": quota,
    }


def _parse_reset_at(text):
    epoch = _rfc3339_to_epoch_ms(text)
    if epoch is None:
        raise ResumeQueueError(f"--quota-reset-at is not RFC3339: {text!r}")
    return epoch


def resume_main(args, all_evals):
    """Reset-gated, validated resume of a provider-quota checkpoint.

    Returns the process exit code (2 usage/validation, 3 reset-not-due or a
    later quota stop, 0/1 measured outcome). Never sleeps and never uses
    `opencode run --continue`.
    """
    try:
        queue = load_resume_queue(args.resume_queue)
    except ResumeQueueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    checkpoint_dir = os.path.dirname(os.path.abspath(args.resume_queue))
    if args.logs_dir and (os.path.realpath(args.logs_dir)
                          != os.path.realpath(checkpoint_dir)):
        print("error: --logs-dir must match the resume checkpoint directory "
              f"({checkpoint_dir})", file=sys.stderr)
        return 2

    checkpoint_model = queue.get("model")
    if args.model and checkpoint_model and args.model != checkpoint_model:
        print(f"error: --model {args.model!r} conflicts with the checkpoint "
              f"model {checkpoint_model!r}", file=sys.stderr)
        return 2
    model = args.model or checkpoint_model

    by_key = {eval_key(e): e for e in all_evals}
    selected = []
    for item in queue["selection"]:
        e = by_key.get(item["key"])
        if e is None:
            print(f"error: resume queue names an eval that no longer exists: "
                  f"{item['key']}", file=sys.stderr)
            return 2
        if eval_fingerprint(e) != item["fingerprint"]:
            print(f"error: eval contract changed since the checkpoint: "
                  f"{item['key']}", file=sys.stderr)
            return 2
        selected.append(e)
    selected_by_key = {eval_key(e): e for e in selected}

    selection_order = [item["key"] for item in queue["selection"]]
    requested = set(queue["pending"])
    if requested - set(selection_order):
        print("error: resume queue pending names an unselected eval",
              file=sys.stderr)
        return 2
    pending = [key for key in selection_order if key in requested]

    quota = queue.get("quota") or {}
    reset_at = None
    if args.quota_reset_at:
        try:
            reset_at = _parse_reset_at(args.quota_reset_at)
        except ResumeQueueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    elif isinstance(quota.get("reset_at_epoch_ms"), int):
        reset_at = quota["reset_at_epoch_ms"]
    if reset_at is None:
        print("error: the checkpoint carries no reset instant; supply "
              "--quota-reset-at <RFC3339>", file=sys.stderr)
        return 2

    now_ms = int(time.time() * 1000)
    if now_ms < reset_at:
        print(f"provider quota reset not due until epoch {reset_at}ms; no "
              "model call made", file=sys.stderr)
        return 3
    if not pending:
        print("resume queue already complete; no model call made")
        return 0

    results = dict(queue.get("results") or {})
    logs_dir = checkpoint_dir
    stub_calls = {}

    def get_output(e, turn=None):
        if args.stub_output is not None:
            return stub_result(e, args.stub_output, stub_calls)
        return invoke_opencode(e, model=model, turn=turn)

    def persist(pending_keys, completed=False):
        queue["results"] = results
        queue["pending"] = list(pending_keys)
        queue["updated_at"] = _utc_now_iso()
        if completed:
            queue["completed_at"] = _utc_now_iso()
        write_resume_queue(args.resume_queue, queue)

    for index, key in enumerate(list(pending)):
        e = selected_by_key[key]
        quota_out = {}
        try:
            passed, missing, path = run_eval(
                e, get_output, logs_dir=logs_dir, model=model,
                max_retries=args.max_retries, quota_out=quota_out)
        except Exception as exc:  # isolate a crash like the main loop does
            path = _record_infra_error(e, exc, logs_dir=logs_dir, model=model)
            passed, missing = False, [str(exc)]
        if passed is None:
            queue["quota"] = quota_out.get("signal") or quota
            persist(pending[index:])
            print(f"INFRA  {key}  -> {path}")
            print("another provider quota window was hit; checkpoint updated",
                  file=sys.stderr)
            return 3
        rec = _last_record(path)
        results[key] = {
            "eval_pass": bool(passed),
            "outcome": rec.get("outcome"),
            "model": rec.get("model"),
            "run_id": rec.get("run_id"),
        }
        print(f"{'PASS' if passed else 'FAIL'}  {key}  -> {path}")
        persist(pending[index + 1:])

    queue["quota"] = quota
    persist([], completed=True)
    failed = [k for k, v in results.items() if not v.get("eval_pass")]
    if failed:
        print(f"{len(failed)} resumed eval(s) recorded a content failure",
              file=sys.stderr)
        return 1
    print("all resumed evals passed")
    return 0


# ---------------------------------------------------------------------------
# RM-056 D3: lane marks ride `detail` prefixes + `model` (log_run.build_record
# drops unknown keys, so novel per-record fields would be silently lost).
# The single switch annotation carries kind=eval/eval_pass=None so it never
# counts toward a pass rate (query_runs skips eval_pass=None before counting);
# the degradation evidence itself rides EVERY provider-classed death record's
# `detail` prefix (RM-056 residual fix b — no separate evidence record).
# ---------------------------------------------------------------------------

def _write_switch_record(primary_label, fallback, keys, classes=None, logs_dir=None):
    evidence = ", ".join(sorted(classes or [])) or "provider-classed infra deaths"
    detail = (FALLBACK_SWITCH_PREFIX
              + f"{primary_label} -> {fallback}; per-run; evidence: "
              + f"{evidence} ({', '.join(keys)})")[:DETAIL_MAX]
    return log_run.log_record({
        "kind": "eval", "skill": None, "agent": None,
        "model": fallback, "outcome": "error",
        "eval_pass": None, "detail": detail,
    }, logs_dir=logs_dir)


def _write_ceiling_record(fallback, spend, ceiling, remainder, logs_dir=None):
    detail = (FALLBACK_CEILING_PREFIX
              + f"fallback spend ${spend:.4f} > ceiling ${ceiling:.2f}; "
              + "deferred remainder: " + (", ".join(remainder) or "(none)"))[:DETAIL_MAX]
    return log_run.log_record({
        "kind": "eval", "skill": None, "agent": None,
        "model": fallback, "outcome": "error",
        "eval_pass": None, "detail": detail,
    }, logs_dir=logs_dir)


def _emit(message, file=None):
    """Print a runner status line and flush it immediately (AC5 / F5, D2).

    Detached launches block-buffer stdout, so per-eval progress, warnings,
    the zero-selection diagnostics, and the final summary must flush or they
    surface only at process exit (friction-log item 5, 2026-10-09).
    """
    print(message, file=file, flush=True)


def lane_model(lane_state, primary):
    """The model the runner must actually invoke right now (RM-056 D2).

    The primary lane (`--model`) until the per-run switch fires, the fallback
    id after. Both the real `opencode run --model` argument AND the record's
    attribution go through this holder, so a post-switch record never carries
    the dead lane's name while the process still calls it (true attribution).
    """
    if lane_state and lane_state.get("active"):
        return lane_state.get("fallback_model") or primary
    return primary


def model_lane(model):
    """Plain lane label for a concrete `--model` id (AC1 conflict reporting).

    Maps the flag to the manifest `default_model_tier` vocabulary
    (`free` / `go` / `zen`) plus the legacy direct-key lane (`deepseek`).
    Unknown ids map to `unknown`, so they always disagree with a declared
    tier and are surfaced rather than silently accepted.
    """
    m = model or ""
    if m.endswith("-free"):
        return "free"
    if m.startswith(GO_LANE_PREFIX):
        return "go"
    if m.startswith(DIRECT_LANE_PREFIX):
        return "deepseek"
    if m.startswith("opencode/"):
        return "zen"
    return "unknown"


def tier_conflict_warnings(evals, model, ci_mode=False):
    """One WARNING per skill whose declared manifest tier disagrees with
    the explicit `--model` lane (AC1 / F2, D2).

    Precedence: `--model` WINS; the warning names both and says so. Only a
    skill that actually declared a `default_model_tier` (per-eval or
    top-level) is considered — the loader's `free` fallback is not a
    declaration. Non-CI only: under `--ci` the `assert_ci_free_model` gate
    owns the lane decision, so this never fires there. Bounded to one line
    per skill.
    """
    if ci_mode or not model:
        return []
    lane = model_lane(model)
    out, seen = [], set()
    for e in evals:
        if not e.get("tier_declared") or e["skill"] in seen:
            continue
        if e["model_tier"] != lane:
            seen.add(e["skill"])
            out.append(
                f"warning: {e['skill']} manifest default_model_tier="
                f"{e['model_tier']!r} disagrees with --model lane {lane!r} "
                f"({model!r}); --model wins")
    return out


def selection_diagnostics(evals, include_deferred=False, ci_mode=False,
                          quarantined=None, include_quarantine=False,
                          skill=None):
    """Decision-grade lines explaining an empty selection (AC4 / F4b, D2).

    Per skill, counts the evals excluded by each gate (quarantined /
    deferred / tier) and names the flag that re-includes them. Returns [] when
    no gate accounts for the exclusions (a `--skill` typo, `--limit 0`, or an
    empty marker selection), so the caller falls back to the bare message.
    """
    if isinstance(skill, str):
        skill = [skill]
    quarantined = quarantined or set()
    by_skill = {}
    for e in evals:
        if skill and e["skill"] not in skill:
            continue
        c = by_skill.setdefault(
            e["skill"], {"deferred": 0, "tier": 0, "quarantined": 0})
        if e["deferred"]:
            if not include_deferred:
                c["deferred"] += 1
        elif ci_mode and e["model_tier"] in ("go", "zen"):
            c["tier"] += 1
        if quarantined and not include_quarantine and eval_key(e) in quarantined:
            c["quarantined"] += 1
    lines = []
    for name in sorted(by_skill):
        c = by_skill[name]
        parts = []
        if c["quarantined"]:
            parts.append(f"{c['quarantined']} quarantined "
                         f"(re-include with --include-quarantine)")
        if c["deferred"]:
            parts.append(f"{c['deferred']} deferred "
                         f"(re-include with --include-deferred)")
        if c["tier"]:
            parts.append(f"{c['tier']} tier-excluded (CI free-only mode)")
        if parts:
            lines.append(f"no evals selected for {name}: " + ", ".join(parts))
    return lines


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    p = argparse.ArgumentParser(description="Run behavioral eval suite.")
    p.add_argument("--list", action="store_true",
                   help="Print the included eval set and exit (no agent calls).")
    p.add_argument("--include-deferred", action="store_true",
                   help="Also include evals flagged deferred:true.")
    p.add_argument("--limit", type=int, default=None,
                   help="Run only the first N included evals (subset sharding).")
    p.add_argument("--skill", action="append", default=None,
                   help="Run only evals for this skill (repeatable; subset sharding). "
                        "The Layer 3 workflow passes one --skill per changed skill.")
    p.add_argument("--default", dest="default_only", action="store_true",
                   help="Run each selected skill's single default-marked eval "
                        "(fallback: first eval in file order). Layer 3 skill path.")
    p.add_argument("--core", dest="core_only", action="store_true",
                   help="Run the core-marked evals (the six core skills' default "
                        "evals). Layer 3 harness path.")
    p.add_argument("--logs-dir", default=None,
                   help="Log directory (default repo logs/).")
    p.add_argument("--skills-root", default=SKILLS_ROOT,
                   help="Override the skills root (testing).")
    p.add_argument("--quarantine-file", default=None,
                   help="Quarantine state file (default <logs-dir>/quarantine.json).")
    p.add_argument("--no-quarantine", action="store_true",
                   help="Never read/write quarantine state (Layer 2 advisory local "
                        "runs MUST pass this; quarantine is CI-owned).")
    p.add_argument("--include-quarantine", action="store_true",
                   help="Run quarantined evals anyway (explicit opt-in).")
    p.add_argument("--max-retries", type=int, default=1,
                   help="Max transient-failure retries per eval (default 1).")
    p.add_argument("--no-preflight", action="store_true",
                   help="Skip the `opencode models` preflight (offline/dev runs).")
    p.add_argument("--ci", action="store_true",                   help="Enforce free-tier-only (skip go/zen evals); also auto-enabled "
                        "by AI_FRAMEWORK_FREE_TIER or CI env.")
    p.add_argument("--model", default=None,
                   help="Concrete model ID for `opencode run --model` "
                        "(e.g. opencode/nemotron-3-ultra-free). CI MUST set this: "
                        "opencode's environment default on a fresh runner is not "
                        "guaranteed to be a live free model (RM-002 AC5, 2026-09-16). "
                        "The ID is a binding — keep it in step with "
                        "reference/model-routing.md's free generalist.")
    p.add_argument("--stub-output", default=None,
                   help="Hermetic test mode: use this fixed output for every eval "
                        "instead of invoking opencode. 'ALL' passes every eval; "
                        "':MISS:' forces a permanent (non-transient) failure; "
                        "':FLAKY:' emits a transient error first, then passes "
                        "(exercises the retry path). RM-056 rehearsal modes: "
                        "':FALLBACK-DRILL:' replays the provider-classed death "
                        "class then a healthy fallback lane; ':STALL-DRILL:' "
                        "replays the zero-event stall class (first stdout line "
                        "present) that CI retried instead of switching; "
                        "':STALL-NOFIRST-DRILL:' replays its launch/env "
                        "negative (no first line; must never switch); "
                        "':EXTERNAL-REJECT:' "
                        "replays the env class that must never switch. Typed "
                        "evals are synthesized to match their expect block.")
    p.add_argument("--event-fixture", default=None,
                   help="Hermetic replay (RM-003 pass 5): path to a recorded "
                        "event-stream file (events.jsonl) or its directory; "
                        "replays it through the typed matcher instead of invoking "
                        "opencode (no model, no network). The directory is the "
                        "workdir for artifact predicates.")
    p.add_argument("--resume-queue", default=None,
                   help="RM-079: resume the pending cases of a provider-quota "
                        "checkpoint (provider-quota-resume.json) after its reset. "
                        "Evidence dir defaults to the checkpoint's parent.")
    p.add_argument("--quota-reset-at", default=None,
                   help="RM-079: RFC3339 reset instant for --resume-queue when the "
                        "checkpoint carries no reset metadata. Never guessed, never "
                        "slept until.")
    args = p.parse_args(argv)

    all_evals = load_skill_evals(args.skills_root)
    if args.resume_queue:
        return resume_main(args, all_evals)
    ci_mode = args.ci or bool(os.environ.get("AI_FRAMEWORK_FREE_TIER")) or bool(os.environ.get("CI"))
    if args.model and ci_mode:
        try:
            assert_ci_free_model(args.model)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
    if ci_mode and not args.model:
        _emit("warning: --model not set in CI mode; opencode will use its "
              "environment default, which is NOT guaranteed to be a live free "
              "model (RM-002 AC5)", file=sys.stderr)

    # AC1 (D2): a declared manifest tier that disagrees with an explicit
    # --model is surfaced once per skill; the flag wins (non-CI only).
    for warning in tier_conflict_warnings(all_evals, args.model,
                                          ci_mode=ci_mode):
        _emit(warning)

    # Quarantine is CI-owned: enabled by default (the CI jobs rely on it) but
    # Layer 2 advisory local runs MUST opt out with --no-quarantine.
    quarantine_path = None
    if not args.no_quarantine:
        quarantine_path = args.quarantine_file or os.path.join(
            args.logs_dir or log_run.DEFAULT_LOGS_DIR, "quarantine.json")
    quarantined = quarantine.quarantined_keys(quarantine_path) if quarantine_path else set()

    selected = filter_evals(all_evals, include_deferred=args.include_deferred,
                            limit=args.limit, skill=args.skill, ci_mode=ci_mode,
                            quarantined=quarantined,
                            include_quarantine=args.include_quarantine,
                            default_only=args.default_only,
                            core_only=args.core_only)

    if args.list:
        _emit(f"included evals: {len(selected)}")
        deferred_excluded = (
            0 if args.include_deferred
            else sum(1 for e in all_evals if e["deferred"])
        )
        if deferred_excluded:
            _emit(f"deferred: {deferred_excluded} excluded by default "
                  f"(pass --include-deferred to include)")
        paid_excluded = sum(
            1 for e in all_evals
            if ci_mode and not e["deferred"] and e["model_tier"] in ("go", "zen")
        )
        if paid_excluded:
            _emit(f"paid-tier: {paid_excluded} excluded by CI mode "
                  f"(free-only; see reference/model-routing.md)")
        if quarantined and not args.include_quarantine:
            excluded = sum(1 for e in all_evals
                           if not e["deferred"] and eval_key(e) in quarantined)
            if excluded:
                _emit(f"quarantined: {excluded} excluded by quarantine "
                      f"(pass --include-quarantine to include)")
        for e in selected:
            tag = "deferred" if e["deferred"] else "eval"
            _emit(f"  [{tag}] {e['skill']}#{e['eval_id']} (tier={e['model_tier']})")
        return 0

    if not selected:
        # AC4 (D2): name the gate(s) that excluded the evals and the flag that
        # re-includes them, per skill — never a silent bare no-op.
        diag = selection_diagnostics(
            all_evals, include_deferred=args.include_deferred, ci_mode=ci_mode,
            quarantined=quarantined,
            include_quarantine=args.include_quarantine, skill=args.skill)
        if diag:
            for line in diag:
                _emit(line, file=sys.stderr)
        else:
            _emit("no evals selected", file=sys.stderr)
        return 0

    _stub_calls = {}

    def get_output(e, turn=None):
        if args.event_fixture:
            return load_event_fixture(args.event_fixture)
        if args.stub_output is not None:
            return stub_result(e, args.stub_output, _stub_calls, state)
        # RM-056 D2: the real invocation follows the per-run lane holder, so a
        # post-switch eval genuinely runs on the fallback lane — not merely
        # attributed to it.
        return invoke_opencode(e, model=lane_model(state, args.model), turn=turn)

    # Catalog preflight (2026-09-28, RM-021): ADVISORY only. `opencode models`
    # is not a reliable oracle across environments (CI lists 12 gateway models
    # and omits the direct-key lane the suite uses), so a listing gap must
    # never block a suite. The real guard is the consecutive-death early abort
    # in the loop below. Skipped in stub/fixture mode (no model call).
    if (args.model and not args.stub_output and not args.event_fixture
            and not args.no_preflight):
        ok, why = preflight_model(args.model)
        if ok is not True:
            _emit(f"warning: preflight: {why}", file=sys.stderr)

    # RM-056: log-proven per-run lane fallback. The primary lane is the
    # `--model` flag (unchanged); on a proven MODEL/service degradation the run
    # switches — for that run only, never a re-bind — to the direct-key
    # `deepseek/deepseek-flash` lane and marks it in the run log.
    cfg = fallback_config(os.environ)
    primary_label = args.model or "environment default"
    state = {
        "enabled": cfg["enabled"],
        "fallback_model": cfg["model"],
        "has_key": bool(os.environ.get("DEEPSEEK_API_KEY")),
        "active": False,
        "switched": False,
        "spend": 0.0,
        "ceiling": cfg["ceiling_usd"],
        "eval_deaths": cfg["eval_deaths"],
        "max_reruns": cfg["max_reruns"],
        "eval_trigger": False,
        # RM-056 residual fix: the run's degradation window — consecutive
        # provider-classed deaths (T1), the eval keys that contributed one
        # (for the post-switch re-attempt pass), and the trigger classes
        # (named in the lane-switch mark).
        "consecutive_deaths": 0,
        "degraded_evals": set(),
        "window_classes": set(),
    }
    # The per-eval trigger covers both the single-canary job and a multi-eval
    # shard where exactly one eval contributes the provider-classed deaths
    # (weekly-eval-recovery AC1, 2026-12-18): the run-level T1/T2 counter still
    # owns aggregate degradation.
    provider_dead = 0
    attempted = 0
    latest = {}
    reruns = {}

    def _ceiling_stop(remainder):
        """Write the ceiling record (naming the deferred remainder), emit the
        run report summary, and return the distinct exit 4 (RM-056 D5 / AC9)."""
        _write_ceiling_record(state["fallback_model"], state["spend"],
                              state["ceiling"], remainder, logs_dir=args.logs_dir)
        _emit(f"fallback ceiling reached: ${state['spend']:.4f} > "
              f"${state['ceiling']:.2f}; stopping. deferred remainder: "
              f"{', '.join(remainder) or '(none)'}", file=sys.stderr)
        _emit("run report emitted (run log + ceiling record); "
              "exit 4 (fallback-ceiling stop)", file=sys.stderr)
        return 4

    for i, e in enumerate(selected):
        model_now = lane_model(state, args.model)
        quota_out = {}
        # RM-021 AC2: isolate per-eval exceptions so one crash cannot drop the
        # rest of the shard. Record an infra error and continue.
        try:
            passed, missing, path = run_eval(e, get_output, logs_dir=args.logs_dir,
                                             model=model_now,
                                             max_retries=args.max_retries,
                                             quarantine_path=quarantine_path,
                                             lane_state=state,
                                             quota_out=quota_out)
        except Exception as exc:
            path = _record_infra_error(e, exc, logs_dir=args.logs_dir,
                                       model=model_now)
            passed, missing = False, [str(exc)]
        attempted += 1
        latest[eval_key(e)] = _last_record(path)
        rec = latest[eval_key(e)]
        if passed is None:
            # RM-079: one provider 429 stops the selected run at the quota
            # boundary — no retry, no continuation, no fallback re-attempt, no
            # completeness gate, no quarantine. Persist the resume queue.
            _emit(f"INFRA  {e['skill']}#{e['eval_id']}  -> {path}")
            _emit(f"      {rec.get('detail') or 'provider quota'}",
                  file=sys.stderr)
            queue_path = os.path.join(
                args.logs_dir or log_run.DEFAULT_LOGS_DIR,
                RESUME_QUEUE_FILENAME)
            checkpoint = build_resume_queue(
                selected, latest, quota_out.get("signal"), args.model)
            write_resume_queue(queue_path, checkpoint)
            _emit(f"provider quota stop; resume queue written: {queue_path} "
                  f"(exit 3)", file=sys.stderr)
            return 3
        status = "PASS" if passed else "FAIL"
        _emit(f"{status}  {e['skill']}#{e['eval_id']}  -> {path}")
        if not passed:
            if rec.get("outcome") == "error":
                # Infra death, not a content miss: printing "missing: ..." here
                # made a model/provider failure look like a failed assertion in
                # CI logs (RM-021, 2026-09-28).
                _emit(f"      infra error: {rec.get('detail') or 'dead session'}")
                if is_provider_classed_error(rec.get("detail")):
                    provider_dead += 1
            else:
                for m in missing:
                    _emit(f"      missing: {m[:120]}")

        # Spend guardrail (RM-056 D5): only fallback-attributed runs accrue.
        if state["active"]:
            state["spend"] += float(rec.get("cost") or 0.0)
            if state["spend"] > state["ceiling"]:
                return _ceiling_stop([eval_key(x) for x in selected[i + 1:]])

        # Trigger evaluation (RM-056 D1). T1 = consecutive provider-classed
        # deaths, counted from the death records themselves so a single eval's
        # fresh-retry budget can arm the switch (the failed live smoke); T2 =
        # provider-classed share of the run; T-eval = the per-eval single-canary
        # path. The consecutive counter is maintained by run_eval's
        # `_note_provider_death` as each death record is written.
        if not state["active"]:
            t1 = state.get("consecutive_deaths", 0) >= cfg["deaths"]
            t2 = (attempted >= cfg["min_attempted"] and provider_dead > 0
                  and (provider_dead / attempted * 100.0) >= cfg["infra_share"])
            t_eval = bool(state.get("eval_trigger"))
            state["eval_trigger"] = False
            if t1 or t2 or t_eval:
                keys = sorted(state.get("degraded_evals") or {eval_key(e)})
                if state["enabled"] and state["has_key"]:
                    _write_switch_record(primary_label, cfg["model"], keys,
                                         state.get("window_classes"),
                                         logs_dir=args.logs_dir)
                    state["switched"] = True
                    state["active"] = True
                    _emit(f"lane switched for this run: {primary_label} -> "
                          f"{cfg['model']} (evidence in the death records)",
                          file=sys.stderr)
                elif state["enabled"] and not state["has_key"]:
                    _emit("lane-fallback-unavailable: DEEPSEEK_API_KEY not set",
                          file=sys.stderr)
                    return 3
                elif t1:
                    # Degradation proven (the death records carry the evidence
                    # mark) but the fallback is not opted in: today's early
                    # abort, evidence still in the log.
                    _emit("aborting: model resolution failed for 3 consecutive "
                          "turns (infra, not a regression)", file=sys.stderr)
                    return 3
                # A t2/t_eval trigger without the opt-in leaves behavior as
                # today (no abort) — only the evidence is now in the log.

    # RM-056 D2 + residual fix (c): re-attempt the degraded evals on the
    # fallback lane. An eval qualifies when it contributed a provider-classed
    # death to the run's window (verdict-less fresh-retry deaths included), its
    # latest record is not already a pass, and it has not exhausted MAX_RERUNS.
    if state["active"]:
        for i, e in enumerate(selected):
            key = eval_key(e)
            if key not in (state.get("degraded_evals") or set()):
                continue
            if (latest.get(key) or {}).get("eval_pass") is True:
                continue
            if reruns.get(key, 0) >= int(state["max_reruns"]):
                continue
            reruns[key] = reruns.get(key, 0) + 1
            try:
                passed, missing, path = run_eval(
                    e, get_output, logs_dir=args.logs_dir,
                    model=state["fallback_model"],
                    max_retries=args.max_retries,
                    quarantine_path=quarantine_path, lane_state=state)
            except Exception as exc:
                path = _record_infra_error(e, exc, logs_dir=args.logs_dir,
                                           model=state["fallback_model"])
                passed, missing = False, [str(exc)]
            latest[key] = _last_record(path)
            state["spend"] += float(latest[key].get("cost") or 0.0)
            _emit(f"{'PASS' if passed else 'FAIL'}  {e['skill']}#{e['eval_id']}"
                  f"  -> {path} (fallback re-attempt)")
            if state["spend"] > state["ceiling"]:
                return _ceiling_stop([eval_key(x) for x in selected[i + 1:]])

    failed = sum(1 for e in selected
                 if not (latest.get(eval_key(e)) or {}).get("eval_pass"))

    # RM-021 AC2: assert every selected eval has a final content record.
    # Use the effective logs dir: the per-change lane invokes the runner
    # without --logs-dir, so args.logs_dir is None there (2026-10-03 fix —
    # passing None false-failed every selected eval after they had passed).
    missing_keys = _missing_eval_keys(
        selected, args.logs_dir or log_run.DEFAULT_LOGS_DIR)
    if missing_keys:
        _emit(f"\ncompleteness check failed: {len(missing_keys)} selected eval(s) "
              f"have no final record: {', '.join(missing_keys)}",
              file=sys.stderr)
        return 1

    if failed:
        _emit(f"\n{failed} eval(s) failed regression gate", file=sys.stderr)
        return 1
    _emit("\nall included evals passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
