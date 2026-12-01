#!/usr/bin/env python3
"""free_tier_report — seven-day p95 quota report from the hourly sampler.

The sampler (`free_tier_usage.py --output ...`, cron `17 * * * *`) appends one
JSON blob per run to `data/free_tier_usage.log` and overwrites the latest in
`data/free_tier_usage.json`. This tool turns that history into the evidence
the market-readiness audit asks for: quota fraction at p95 traffic over seven
UTC days, with an explicit freshness cutoff.

Honesty rules (these are the point of the tool):
  * a UTC day with no samples is MISSING, never zero — missing measurements
    are never backfilled (audit: "prohibit backfilling missing measurements
    with zeroes");
  * a day with fewer than COVERAGE_MIN_HOUR distinct sample hours is PARTIAL
    and is EXCLUDED from the p95 (an hourly cron yields 24; 20 is the bar);
  * fewer than 7 fully-covered days -> the seven-day claim cannot be made:
    exit 2 with the exact count, do not publish a partial p95 as if it were
    the window;
  * the latest sample older than MAX_SAMPLE_AGE (or on a previous UTC day)
    -> `stale`, exit 2: yesterday's sample must not label today healthy.

Exit codes mirror free_tier_usage: 0 = window complete and under threshold,
1 = at least one metric at/above the 70% local warning, 2 = unavailable /
stale / insufficient window.

Usage:
  python3 deploy/free_tier_report.py                 # markdown to stdout
  python3 deploy/free_tier_report.py --json          # machine readable
  python3 deploy/free_tier_report.py --log PATH --latest PATH
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_LOG = REPO / "data" / "free_tier_usage.log"
DEFAULT_LATEST = REPO / "data" / "free_tier_usage.json"

WINDOW_DAYS = 7
COVERAGE_MIN_HOURS = 20        # of 24 hourly samples; 4 missed is tolerated
MAX_SAMPLE_AGE_HOURS = 2       # same rule as free_tier_usage.check_file
THRESHOLD = 0.70               # local warning line (70%)


def iter_reports(path: Path):
    """Yield every JSON object in an append-only log of pretty-printed blobs.

    The log is a concatenation of `json.dumps(..., indent=2)` documents with
    no separator, so the stream is decoded by raw_decode scanning — robust to
    partial trailing writes (a half-written last blob is skipped, not fatal).
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    decoder = json.JSONDecoder()
    idx, n = 0, len(text)
    while idx < n:
        start = text.find("{", idx)
        if start < 0:
            return
        try:
            obj, end = decoder.raw_decode(text, start)
        except ValueError:
            idx = start + 1          # skip this brace, keep scanning
            continue
        if isinstance(obj, dict) and "observed_at" in obj:
            yield obj
        idx = end


def _day_of(report: dict) -> str | None:
    """The UTC day the sample MEASURES (period_start), else its observed day."""
    for key in ("period_start", "observed_at"):
        value = report.get(key)
        if isinstance(value, str) and len(value) >= 10:
            return value[:10]
    return None


def _hour_of(report: str) -> str:
    return report[11:13] if len(report) >= 13 else ""


def p95(values: list[float]) -> float | None:
    """Nearest-rank p95 (ceil) — small N, no interpolation surprises."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return float(ordered[rank - 1])


def build(log: Path, latest: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    reports = list(iter_reports(log))
    if not reports and latest.is_file():
        try:
            reports = [json.loads(latest.read_text(encoding="utf-8"))]
        except (OSError, ValueError):
            reports = []

    # newest sample first for freshness; days measured by period_start
    reports.sort(key=lambda r: str(r.get("observed_at") or ""), reverse=True)
    latest_observed = None
    for r in reports:
        try:
            latest_observed = datetime.fromisoformat(
                str(r["observed_at"]).replace("Z", "+00:00"))
            break
        except ValueError:
            continue

    freshness = "unknown"
    if latest_observed is None:
        freshness = "unavailable"
    else:
        age_h = (now - latest_observed).total_seconds() / 3600.0
        same_day = latest_observed.astimezone(timezone.utc).date() == now.date()
        freshness = ("fresh" if age_h <= MAX_SAMPLE_AGE_HOURS and same_day
                     else "stale")

    # window = the WINDOW_DAYS UTC days ending with the newest measured day
    end_day = (latest_observed.astimezone(timezone.utc).date()
               if latest_observed else now.date())
    window = [(end_day - timedelta(days=i)).isoformat()
              for i in range(WINDOW_DAYS - 1, -1, -1)]

    by_day: dict[str, dict] = {d: {"hours": set(), "reports": []} for d in window}
    for r in reports:
        day = _day_of(r)
        if day in by_day:
            by_day[day]["reports"].append(r)
            hour = _hour_of(str(r.get("observed_at") or ""))
            if hour:
                by_day[day]["hours"].add(hour)

    days, missing, partial = [], [], []
    for day in window:
        info = by_day[day]
        hours = len(info["hours"])
        if not info["reports"]:
            state = "missing"
            missing.append(day)
        elif hours < COVERAGE_MIN_HOURS:
            state = "partial"
            partial.append(day)
        else:
            state = "covered"
        days.append({"day": day, "state": state, "samples": len(info["reports"]),
                     "hours": hours})

    covered = [d for d in days if d["state"] == "covered"]
    complete = len(covered) == WINDOW_DAYS

    # per-metric p95 across fully-covered days only (never over partial days)
    metrics: dict[str, dict] = {}
    names: set[str] = set()
    for d in covered:
        for r in by_day[d["day"]]["reports"]:
            names.update((r.get("metrics") or {}).keys())
    for name in sorted(names):
        daily: list[float] = []
        limit = None
        for d in covered:
            values = [float((r["metrics"].get(name) or {}).get("used", 0))
                      for r in by_day[d["day"]]["reports"]
                      if isinstance((r["metrics"].get(name) or {}).get("used"),
                                    (int, float))]
            if values:
                daily.append(max(values))   # same-day samples are cumulative
            lim = (r["metrics"].get(name) or {}).get("daily_limit")
            if isinstance(lim, (int, float)):
                limit = lim
        p = p95(daily)
        if p is None or not isinstance(limit, (int, float)) or limit <= 0:
            continue
        metrics[name] = {"p95_daily_used": p, "daily_limit": limit,
                         "fraction": p / limit,
                         "threshold": p / limit >= THRESHOLD,
                         "days_sampled": len(daily)}

    warnings = sorted(k for k, v in metrics.items() if v["threshold"])
    if freshness != "fresh":
        verdict, code = freshness, 2
    elif not complete:
        verdict, code = "insufficient-window", 2
    elif warnings:
        verdict, code = "threshold", 1
    else:
        verdict, code = "healthy", 0

    return {
        "verdict": verdict,
        "exit_code": code,
        "freshness": freshness,
        "latest_observed_at": (latest_observed.isoformat()
                               if latest_observed else None),
        "window": window,
        "days": days,
        "covered_days": len(covered),
        "missing_days": missing,
        "partial_days": partial,
        "complete": complete,
        "threshold": THRESHOLD,
        "local_warnings": warnings,
        "metrics": metrics,
        "source_log": str(log),
        "samples_total": len(reports),
    }


def render(doc: dict) -> str:
    lines = [
        "Free-tier seven-day quota report",
        f"verdict: {doc['verdict']} (exit {doc['exit_code']})  "
        f"freshness: {doc['freshness']}  "
        f"latest sample: {doc['latest_observed_at'] or 'none'}",
        f"window: {doc['window'][0]} .. {doc['window'][-1]} UTC  "
        f"covered {doc['covered_days']}/{len(doc['window'])} days  "
        f"({doc['samples_total']} samples read)",
        "",
        "| day | state | samples | distinct hours |",
        "|---|---|---|---|",
    ]
    for d in doc["days"]:
        lines.append(f"| {d['day']} | {d['state']} | {d['samples']} | {d['hours']} |")
    lines += ["", "| metric | p95 daily | daily limit | fraction | ≥70%? |", "|---|---|---|---|---|"]
    for name, m in sorted(doc["metrics"].items(),
                          key=lambda kv: -kv[1]["fraction"]):
        lines.append(f"| {name} | {m['p95_daily_used']:,.0f} | "
                     f"{m['daily_limit']:,.0f} | {m['fraction'] * 100:.3f}% | "
                     f"{'WARN' if m['threshold'] else 'ok'} |")
    if doc["missing_days"]:
        lines.append(f"\nMISSING days (never zero-filled): {', '.join(doc['missing_days'])}")
    if doc["partial_days"]:
        lines.append(f"PARTIAL days (excluded from p95): {', '.join(doc['partial_days'])}")
    if not doc["complete"]:
        lines.append(f"seven-day claim NOT available: only {doc['covered_days']}/{len(doc['window'])} "
                     "fully-covered days — do not publish a partial p95 as the window.")
    if doc["freshness"] != "fresh":
        lines.append(f"freshness {doc['freshness']}: a stale sample must not label today healthy.")
    lines.append("\nRows per stats call: NOT measured here — /api/stats issues six SELECTs "
                 "(one scans models_json with LIMIT 5000); a measured value needs D1 query "
                 "analytics, which this offline report does not read.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG)
    ap.add_argument("--latest", type=Path, default=DEFAULT_LATEST)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)
    doc = build(args.log, args.latest)
    print(json.dumps(doc, indent=2, sort_keys=True, default=str)
          if args.json else render(doc))
    return int(doc["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
