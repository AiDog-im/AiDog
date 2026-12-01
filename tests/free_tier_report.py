#!/usr/bin/env python3
"""Offline honesty tests for deploy/free_tier_report.py.

The report exists to make a seven-day p95 claim ONLY when the data supports
it, so the rules under test are the refusal rules: missing days are never
zero-filled, partial days never enter the p95, a stale sample never labels
today healthy, and an incomplete window never publishes a partial p95.

Run: python3 tests/free_tier_report.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "deploy"))
import free_tier_report as ftr  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}"
          + (f"  ({detail})" if detail and not ok else ""))


def blob(day: str, hour: int, used: int, limit: int, name: str = "workers_pages_requests") -> str:
    observed = f"{day}T{hour:02d}:17:01+00:00"
    return json.dumps({
        "schema_version": 1, "status": "healthy", "threshold": 0.7,
        "observed_at": observed,
        "period_start": f"{day}T00:00:00+00:00",
        "period_end": f"{day}T23:59:59+00:00",
        "metrics": {name: {"used": used, "daily_limit": limit,
                           "fraction": used / limit}},
    }, indent=2)


def write_log(path: Path, blobs: list[str]) -> None:
    path.write_text("\n".join(blobs), encoding="utf-8")


def window_days(end: str) -> list[str]:
    from datetime import date, timedelta
    d = date.fromisoformat(end)
    return [(d - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="ftr_") as td:
        root = Path(td)
        log, latest = root / "usage.log", root / "latest.json"
        now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
        limit = 100_000

        def seven_full(end: str = "2026-12-04", used: int = 5_000) -> list[str]:
            out = []
            for day in window_days(end):
                for hour in range(24):
                    out.append(blob(day, hour, used, limit))
            return out

        # 1. complete fresh window, under threshold -> exit 0
        write_log(log, seven_full())
        doc = ftr.build(log, latest, now=now)
        check("complete fresh window under threshold -> healthy, exit 0",
              doc["verdict"] == "healthy" and doc["exit_code"] == 0
              and doc["covered_days"] == 7, str(doc["verdict"]))
        check("p95 over seven covered days uses the daily value",
              doc["metrics"]["workers_pages_requests"]["p95_daily_used"] == 5_000,
              str(doc["metrics"]))

        # 2. a missing day is MISSING, never zero-filled, and blocks the claim
        blobs = seven_full()
        dead_day = window_days("2026-12-04")[3]
        write_log(log, [b for b in blobs if dead_day not in b])
        doc = ftr.build(log, latest, now=now)
        check("missing day is reported missing, not zero",
              dead_day in doc["missing_days"] and doc["covered_days"] == 6,
              str(doc["missing_days"]))
        check("incomplete window refuses the seven-day claim (exit 2)",
              doc["verdict"] == "insufficient-window" and doc["exit_code"] == 2,
              doc["verdict"])
        check("partial p95 is not published as the window",
              doc["complete"] is False,
              "complete flag must be false when a day is missing")

        # 3. a partial day (fewer than 20 distinct hours) is excluded from p95
        partial_day = window_days("2026-12-04")[2]
        blobs = [b for b in seven_full() if partial_day not in b]
        blobs += [blob(partial_day, h, 99_999, limit) for h in range(3)]
        write_log(log, blobs)
        doc = ftr.build(log, latest, now=now)
        check("partial day excluded from p95 (its high value never wins)",
              partial_day in doc["partial_days"]
              and doc["metrics"]["workers_pages_requests"]["p95_daily_used"] == 5_000,
              str(doc["metrics"]))
        check("partial day still blocks the seven-day claim",
              doc["exit_code"] == 2 and doc["covered_days"] == 6,
              f"exit={doc['exit_code']} covered={doc['covered_days']}")

        # 4. threshold: a fully-covered day at/above 70% -> exit 1
        write_log(log, seven_full(used=int(limit * 0.8)))
        doc = ftr.build(log, latest, now=now)
        check("70%+ on a covered day -> threshold warning, exit 1",
              doc["verdict"] == "threshold" and doc["exit_code"] == 1
              and "workers_pages_requests" in doc["local_warnings"],
              str(doc["local_warnings"]))

        # 5. stale latest sample never labels today healthy
        write_log(log, seven_full())
        stale_now = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
        doc = ftr.build(log, latest, now=stale_now)
        check("stale latest sample -> freshness stale, exit 2",
              doc["freshness"] == "stale" and doc["exit_code"] == 2,
              f"{doc['freshness']} / {doc['exit_code']}")

        # 6. no log at all -> unavailable, never a fabricated healthy
        Path(root / "absent.log").unlink(missing_ok=True)
        doc = ftr.build(root / "absent.log", root / "absent.json", now=now)
        check("no samples at all -> unavailable, exit 2",
              doc["verdict"] == "unavailable" and doc["exit_code"] == 2,
              doc["verdict"])

        # 7. trailing half-written blob is skipped, not fatal
        write_log(log, seven_full()[:10] + ['{"observed_at": "2026-12-04T01:'])
        doc = ftr.build(log, latest, now=now)
        check("trailing partial write is skipped without crashing",
              doc["samples_total"] == 10 and doc["exit_code"] == 2,
              f"n={doc['samples_total']} exit={doc['exit_code']}")

        # 8. render carries the honest refusal lines
        write_log(log, [b for b in seven_full() if window_days("2026-12-04")[3] not in b])
        text = ftr.render(ftr.build(log, latest, now=now))
        check("render states the missing days and the refused claim",
              "MISSING days (never zero-filled)" in text
              and "seven-day claim NOT available" in text)
        check("render does not claim rows-per-call was measured",
              "NOT measured" in text)

    print(f"\n{len(PASS)} pass · {len(FAIL)} fail")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
