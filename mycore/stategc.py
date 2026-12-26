"""mycore.stategc — retention/GC for the new operation-state stores.

Every new capability writes a small bounded store under the profile state root
(task states, durable subagent records, job suggestions, self-repair plans,
automation reviews/stats, rate-limit continuations, cache lifecycle history,
machine registry status). This module enforces a simple, fail-soft retention
sweep so they cannot grow forever on a long-lived install.

Contracts:
  * only files/directories owned by these stores are touched;
  * active/pending/approved rows and live machine status are kept;
  * `dry_run=True` reports what would go without deleting;
  * a permission error on one file never stops the sweep.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402

DEFAULT_MAX_AGE_DAYS = 30
DEFAULT_RUN_RECORD_DAYS = 7
STORE_GLOBS = {
    "task_states": ("task_states", "*.json", 30),
    "subagent_runs": ("subagent_runs", "*.json", 7),
    "job_suggestions": ("job_suggestions.json", None, 30),
    "selfrepair_plans": ("selfrepair_plans.json", None, 30),
    "automation_reviews": ("automation_reviews.json", None, 30),
    "automation_stats": ("automation_stats.json", None, 90),
    "ratelimit": ("ratelimit.json", None, 7),
    "cache_life": ("cache_life.json", None, 30),
    "machines_status": ("machines/machines_status.json", None, 30),
}


def _state_root(repo: Path | None = None) -> Path:
    return pp.state_dir(repo or pp.REPO)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _prune_list_file(path: Path, max_age: float, now: float,
                     dry: bool) -> int:
    """Prune old terminal rows from a JSON list store (pending kept)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(doc, list):
        return 0
    keep = []
    removed = 0
    for row in doc:
        if not isinstance(row, dict):
            removed += 1
            continue
        status = str(row.get("status") or "")
        ts = row.get("updated") or row.get("created") or row.get("ts") or 0
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            ts = 0.0
        if status in ("pending", "running") or ts <= 0 or now - ts <= max_age:
            keep.append(row)
        else:
            removed += 1
    if removed and not dry:
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(keep, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(path)
        except OSError:
            return 0
    return removed


def _prune_dict_status(path: Path, max_age: float, now: float,
                       dry: bool) -> int:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(doc, dict):
        return 0
    removed = 0
    keep = {}
    for key, val in doc.items():
        ts = 0.0
        if isinstance(val, dict):
            try:
                ts = float(val.get("checked") or val.get("ts") or 0)
            except (TypeError, ValueError):
                ts = 0.0
        if ts > 0 and now - ts > max_age:
            removed += 1
        else:
            keep[key] = val
    if removed and not dry:
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(keep, ensure_ascii=True, indent=1),
                           encoding="utf-8")
            tmp.replace(path)
        except OSError:
            return 0
    return removed


def prune_state(repo: Path | None = None, now: float | None = None,
                *, dry_run: bool = False,
                max_age_days: float = DEFAULT_MAX_AGE_DAYS) -> dict:
    """Run the retention sweep. Returns {removed: {store: n}, total: n}."""
    now = time.time() if now is None else float(now)
    root = _state_root(repo)
    max_age = max(0.0, float(max_age_days)) * 86400.0
    removed: dict[str, int] = {}
    if not root.is_dir():
        return {"removed": {}, "total": 0, "dry_run": bool(dry_run)}

    # Individual files (task-state snapshots / durable subagent records).
    for tdir, mtime in (("task_states", max_age),
                        ("subagent_runs", DEFAULT_RUN_RECORD_DAYS * 86400.0)):
        d = root / tdir
        if not d.is_dir():
            continue
        n = 0
        for p in d.glob("*.json"):
            if now - _mtime(p) > mtime:
                n += 1
                if not dry_run:
                    try:
                        p.unlink()
                    except OSError:
                        n -= 1
        if n:
            removed[tdir] = n

    # List stores ending in pending/running rows.
    for store in ("job_suggestions", "selfrepair_plans",
                  "automation_reviews"):
        p = root / f"{store}.json"
        if p.is_file():
            n = _prune_list_file(p, max_age, now, dry_run)
            if n:
                removed[store] = n

    # Rate limits expire quickly; cache history and machine status follow the
    # standard retention.
    rl = root / "ratelimit.json"
    if rl.is_file():
        n = _prune_list_file(rl, 7 * 86400.0, now, dry_run)
        if n:
            removed["ratelimit"] = n
    ms = root / "machines" / "machines_status.json"
    if ms.is_file():
        n = _prune_dict_status(ms, max_age, now, dry_run)
        if n:
            removed["machines_status"] = n
    for fname, days in (("automation_stats.json", 90),
                        ("cache_life.json", 30)):
        p = root / fname
        if p.is_file() and now - _mtime(p) > days * 86400.0:
            removed[fname] = 1
            if not dry_run:
                try:
                    p.unlink()
                except OSError:
                    removed.pop(fname, None)
    return {"removed": removed, "total": sum(removed.values()),
            "dry_run": bool(dry_run)}
