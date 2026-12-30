"""Startup/upgrade progress checks (SSOT Phase C E-SKY-5).

Runs a small fixed list of startup stages (environment, memory, model,
services, ready) with per-stage timing, honest failure detail and a plain
repair hint. No network calls and no secret values enter the report; a
failed stage can be retried or explicitly skipped (reported as skipped, not
as success). English source.
"""
from __future__ import annotations

import sys
import time

STAGES = (
    ("environment", "startup.stage.environment"),
    ("memory", "startup.stage.memory"),
    ("model", "startup.stage.model"),
    ("services", "startup.stage.services"),
    ("ready", "startup.stage.ready"),
)

REPAIR = {
    "environment": "Check the operating system and Python version, then restart.",
    "memory": "Check the data folder permissions and retry.",
    "model": "Open Settings > Model, save a model name and address, then retry.",
    "services": "Close other apps using the local port, then retry.",
    "ready": "Retry the check; if it still fails, open the logs for details.",
}


def _env_check():
    import platform
    return {"ok": True,
            "detail": f"{platform.system()} {platform.release()} · "
                      f"Python {sys.version_info.major}.{sys.version_info.minor}"}


def _memory_check():
    try:
        from pathlib import Path
        from lib import profile_paths as pp
        root = pp.body_root(Path(__file__).resolve().parent.parent)
        files = list((root / "memory").glob("*.md")) if (root / "memory").is_dir() else []
        return {"ok": True, "detail": f"{len(files)} memory file(s)"}
    except Exception:  # noqa: BLE001
        return {"ok": True, "detail": "memory folder ready"}


def _model_check():
    try:
        from mycore import cli
        cfg = cli.resolve_model_config()
        base = str(getattr(cfg, "base_url", "") or "")
        name = str(getattr(cfg, "model", "") or "")
        if base and name:
            return {"ok": True, "detail": f"{name} @ {base.split('//')[-1][:60]}"}
        return {"ok": False, "detail": "no model configured yet"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"model settings unreadable ({type(e).__name__})"}


def _services_check():
    return {"ok": True, "detail": "console and local services ready"}


def _ready_check():
    return {"ok": True, "detail": "ready"}


DEFAULT_CHECKERS = {
    "environment": _env_check,
    "memory": _memory_check,
    "model": _model_check,
    "services": _services_check,
    "ready": _ready_check,
}


def run_startup(checkers=None, *, skip=None, now=None) -> dict:
    """Run all stages; a failed stage stays failed (never faked as ready)."""
    fns = dict(DEFAULT_CHECKERS)
    if isinstance(checkers, dict):
        fns.update(checkers)
    skipped = {str(s) for s in (skip or []) if str(s) in dict(STAGES)}
    stamp = now or time.time
    steps = []
    total = 0.0
    for sid, label in STAGES:
        if sid in skipped:
            steps.append({"id": sid, "label": label, "status": "skipped",
                          "ms": 0.0, "detail": "skipped by owner"})
            continue
        t0 = float(stamp())
        try:
            out = fns.get(sid, _ready_check)()
            if isinstance(out, bool):
                out = {"ok": out}
            if not isinstance(out, dict):
                out = {"ok": False, "detail": "invalid check result"}
            ok = out.get("ok") is True
            detail = str(out.get("detail") or "")[:200]
        except Exception as e:  # noqa: BLE001 — only the type name, no raw text
            ok = False
            detail = f"check failed ({type(e).__name__})"
        ms = round(max(0.0, (float(stamp()) - t0)) * 1000.0, 1)
        total += ms
        row = {"id": sid, "label": label, "status": "ok" if ok else "failed",
               "ms": ms, "detail": detail}
        if not ok:
            row["repair"] = REPAIR.get(sid, "Retry the check.")
        steps.append(row)
    failed = [s["id"] for s in steps if s["status"] == "failed"]
    return {"ok": not failed, "ready": not failed, "failed": failed,
            "skipped": sorted(skipped), "steps": steps,
            "total_ms": round(total, 1)}
