#!/usr/bin/env python3
"""Rolling-window Go-lane cost report (RM-082, cost-aware-model-routing).

Read-only report of the list-price-equivalent usage draw of the OpenCode Go
lane over a rolling window (default 5 hours — the Go 5-hour window) from the
local `opencode.db` `session_message` assistant usage plus the catalog prices.

Usage:
  python3 scripts/model_cost_window.py [--hours 5] [--end RFC3339]
      [--warn-usd 5.00] [--json] [--db PATH] [--catalog PATH]

Exit codes: 0 under the warning threshold; 2 over `--warn-usd`; 1 unreadable
DB/catalog. The DB is opened `file:...?mode=ro`; nothing is written.
"""
import argparse
import datetime
import json
import os
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
DEFAULT_CATALOG = os.path.expanduser("~/.cache/opencode/models.json")
DEFAULT_PROVIDER = "opencode-go"
DEFAULT_HOURS = 5.0
DEFAULT_WARN_USD = 5.0

COST_KEYS = ("input", "output", "cache_read", "cache_write")


def db_path():
    """OPENCODE_DB_PATH > OPENCODE_DB > the vendor location."""
    return (os.environ.get("OPENCODE_DB_PATH")
            or os.environ.get("OPENCODE_DB")
            or DEFAULT_DB)


def parse_rfc3339_ms(text):
    """RFC3339 timestamp -> epoch ms; None when unparsable."""
    if not isinstance(text, str) or not text.strip():
        return None
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.timestamp() * 1000)


def iso_utc(ms):
    return datetime.datetime.fromtimestamp(ms / 1000.0,
                                           datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def load_prices(catalog_path=None, provider=DEFAULT_PROVIDER):
    """`{model_id: {input,output,cache_read,cache_write}}` from the catalog."""
    path = catalog_path or DEFAULT_CATALOG
    with open(path, encoding="utf-8") as fh:
        catalog = json.load(fh)
    models = (catalog.get(provider) or {}).get("models") or {}
    prices = {}
    for model_id, info in models.items():
        cost = (info or {}).get("cost") or {}
        prices[model_id] = {key: float(cost.get(key) or 0.0) for key in COST_KEYS}
    return prices


def _connect_ro(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def read_usage(db, start_ms, end_ms, provider=DEFAULT_PROVIDER):
    """Assistant token rows inside [start_ms, end_ms) for `provider`.

    Returns `[(model_id, {input,output,reasoning,cache_read,cache_write})]`.
    """
    con = _connect_ro(db)
    try:
        rows = con.execute(
            "SELECT data FROM session_message"
            " WHERE type='assistant' AND time_created >= ? AND time_created < ?",
            (start_ms, end_ms)).fetchall()
    finally:
        con.close()
    out = []
    for row in rows:
        try:
            data = json.loads(row["data"] or "{}")
        except ValueError:
            continue
        model = data.get("model") or {}
        if model.get("providerID") != provider:
            continue
        tokens = data.get("tokens") or {}
        cache = tokens.get("cache") or {}
        out.append((str(model.get("id") or "?"), {
            "input": int(tokens.get("input") or 0),
            "output": int(tokens.get("output") or 0),
            "reasoning": int(tokens.get("reasoning") or 0),
            "cache_read": int(cache.get("read") or 0),
            "cache_write": int(cache.get("write") or 0),
        }))
    return out


def _usd(usage, price):
    """List-price-equivalent dollars; reasoning is billed at the output rate."""
    return (usage["input"] * price["input"]
            + (usage["output"] + usage["reasoning"]) * price["output"]
            + usage["cache_read"] * price["cache_read"]
            + usage["cache_write"] * price["cache_write"]) / 1e6


def build_report(db=None, catalog_path=None, end_ms=None, hours=DEFAULT_HOURS,
                 provider=DEFAULT_PROVIDER):
    """Aggregate list-price-equivalent usage by model for the window."""
    if end_ms is None:
        end_ms = int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)
    start_ms = int(end_ms - float(hours) * 3600 * 1000)
    prices = load_prices(catalog_path, provider)
    usage = read_usage(db or db_path(), start_ms, end_ms, provider)

    agg = {}
    for model_id, counts in usage:
        bucket = agg.setdefault(model_id, {"messages": 0, "input": 0, "output": 0,
                                            "reasoning": 0, "cache_read": 0,
                                            "cache_write": 0})
        bucket["messages"] += 1
        for key in ("input", "output", "reasoning", "cache_read", "cache_write"):
            bucket[key] += counts[key]

    rows, unpriced = [], []
    for model_id, counts in agg.items():
        price = prices.get(model_id)
        if price is None:
            unpriced.append(model_id)
            continue
        rows.append({"model": model_id, **counts,
                     "usd": round(_usd(counts, price), 4)})
    total = sum(r["usd"] for r in rows)
    for row in rows:
        row["share"] = round((row["usd"] / total * 100.0) if total else 0.0, 1)
    rows.sort(key=lambda r: (-r["usd"], r["model"]))
    return {"start": iso_utc(start_ms), "end": iso_utc(end_ms),
            "hours": float(hours), "provider": provider,
            "rows": rows, "total_usd": round(total, 4),
            "unpriced_models": sorted(unpriced)}


def format_report(report):
    lines = [f"opencode-go list-price-equivalent usage, "
             f"{report['start']} .. {report['end']} ({report['hours']}h):"]
    for row in report["rows"]:
        lines.append(
            f"  {row['model']:20s} msgs={row['messages']:<5d} "
            f"in={row['input']:,} out={row['output']:,} "
            f"cache_r={row['cache_read']:,} cache_w={row['cache_write']:,} "
            f"${row['usd']:.2f} {row['share']:.1f}%")
    if report["unpriced_models"]:
        lines.append("  unpriced (not in catalog): "
                     + ", ".join(report["unpriced_models"]))
    lines.append(f"  TOTAL ${report['total_usd']:.2f}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Rolling-window Go-lane list-price-equivalent cost report.")
    ap.add_argument("--hours", type=float, default=DEFAULT_HOURS,
                    help="Window length in hours (default 5).")
    ap.add_argument("--end", default=None,
                    help="Window end as RFC3339 (default now).")
    ap.add_argument("--warn-usd", dest="warn_usd", type=float,
                    default=DEFAULT_WARN_USD,
                    help="Exit 2 when the total exceeds this (default 5.00).")
    ap.add_argument("--json", action="store_true", help="Emit JSON.")
    ap.add_argument("--db", default=None, help="opencode.db path.")
    ap.add_argument("--catalog", default=None,
                    help="opencode models.json catalog path.")
    ap.add_argument("--provider", default=DEFAULT_PROVIDER,
                    help="Provider id to price (default opencode-go).")
    args = ap.parse_args(argv)

    end_ms = None
    if args.end:
        end_ms = parse_rfc3339_ms(args.end)
        if end_ms is None:
            print(f"error: --end is not RFC3339: {args.end!r}", file=sys.stderr)
            return 1
    try:
        report = build_report(db=args.db, catalog_path=args.catalog,
                              end_ms=end_ms, hours=args.hours,
                              provider=args.provider)
    except (OSError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return 2 if report["total_usd"] > args.warn_usd else 0


if __name__ == "__main__":
    sys.exit(main())
