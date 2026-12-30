"""Dual-engine task router: live / background / monitor (SSOT Phase C).

Classifies a task with deterministic evidence keywords, allows an explicit
one-click override, and persists routes plus bounded switch events with 0600
atomic writes. It never executes work itself; it only chooses the engine mode
used by mission/execution callers.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

MODES = ("live", "background", "monitor")
OVERRIDES = ("auto",) + MODES
STATE_FILE = "engine_routes.json"
MAX_TASK = 2000
MAX_EVENTS = 30
MAX_ROUTES = 50

# CJK signals are written as escapes to keep source ASCII-only.
_SIGNALS = {
    "monitor": (
        "monitor", "watch for", "watch this", "notify when", "notify me",
        "when it changes", "every hour", "every day", "daily at",
        "schedule", "remind me", "webhook", "poll", "alert me",
        "\u76d1\u63a7", "\u5b9a\u65f6", "\u63d0\u9192", "\u6bcf\u5929",
        "\u5f53\u53d8\u5316", "\u901a\u77e5\u6211",
    ),
    "live": (
        "desktop", "on screen", "screen", "click", "double-click",
        "right-click", "type into", "typing", "keyboard", "mouse",
        "take over", "takeover", "open app", "launch app", "browser",
        "window", "drag", "scroll",
        "\u684c\u9762", "\u70b9\u51fb", "\u952e\u76d8", "\u9f20\u6807",
        "\u6253\u5f00\u5e94\u7528", "\u6d4f\u89c8\u5668", "\u7a97\u53e3",
        "\u63a7\u5236\u7535\u8111", "\u64cd\u4f5c\u7535\u8111",
    ),
    "background": (
        "research", "report", "summarize", "summary", "write", "generate",
        "analyze", "analysis", "file", "download", "convert", "code",
        "build", "index", "organize", "translate", "long task",
        "\u62a5\u544a", "\u603b\u7ed3", "\u5206\u6790", "\u751f\u6210",
        "\u6587\u4ef6", "\u4ee3\u7801", "\u7ffb\u8bd1", "\u6574\u7406",
    ),
}
PRIORITY = ("monitor", "live", "background")


class RouterError(ValueError):
    pass


def classify(task: object, *, override: object = "auto") -> dict:
    if not isinstance(task, str) or not task.strip():
        raise RouterError("task must be a non-empty string")
    text = task.strip()
    if len(text) > MAX_TASK:
        raise RouterError("task is too long")
    ov = str(override or "auto").strip().lower()
    if ov not in OVERRIDES:
        raise RouterError("unknown override: " + ov[:20])
    low = text.lower()
    signals = {}
    for mode in MODES:
        hits = [kw for kw in _SIGNALS[mode] if kw in low]
        signals[mode] = hits[:6]
    if ov != "auto":
        return {"mode": ov, "override": ov, "reason": "user_override",
                "signals": signals, "confidence": 1.0}
    best = "background"
    best_score = 0
    for mode in PRIORITY:
        score = len(signals[mode])
        if score > best_score:
            best_score = score
            best = mode
    if best_score == 0:
        return {"mode": "background", "override": "auto",
                "reason": "default_background", "signals": signals,
                "confidence": 0.25}
    return {"mode": best, "override": "auto", "reason": "keyword_signals",
            "signals": signals,
            "confidence": round(min(0.95, 0.45 + 0.1 * best_score), 2)}


def _state_path(state_dir) -> Path:
    return Path(state_dir) / STATE_FILE


def _load(state_dir) -> dict:
    p = _state_path(state_dir)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("routes"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"routes": {}}


def _save(state_dir, doc: dict) -> None:
    p = _state_path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(doc, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def _trim(routes: dict) -> None:
    rows = sorted(routes.items(),
                  key=lambda kv: float((kv[1] or {}).get("updated_at") or 0))
    while len(rows) > MAX_ROUTES:
        _, old = rows.pop(0)
        routes.pop(old.get("mission_id") or "", None)


def create_route(mission_id: str, task: str, state_dir, *,
                 override: str = "auto", now: float | None = None) -> dict:
    mid = str(mission_id or "").strip()
    if not mid or len(mid) > 80:
        raise RouterError("bad mission id")
    stamp = time.time() if now is None else float(now)
    route = classify(task, override=override)
    row = {"mission_id": mid, "mode": route["mode"],
           "override": route["override"], "reason": route["reason"],
           "signals": route["signals"], "confidence": route["confidence"],
           "created_at": stamp, "updated_at": stamp,
           "events": [{"kind": "route", "mode": route["mode"],
                       "at": stamp}]}
    doc = _load(state_dir)
    doc["routes"][mid] = row
    _trim(doc["routes"])
    _save(state_dir, doc)
    return dict(row)


def get_route(mission_id: str, state_dir) -> dict | None:
    row = _load(state_dir).get("routes", {}).get(str(mission_id or ""))
    return dict(row) if isinstance(row, dict) else None


def switch_mode(mission_id: str, mode: str, state_dir, *,
                now: float | None = None) -> dict:
    new_mode = str(mode or "").strip().lower()
    if new_mode not in MODES:
        raise RouterError("unknown mode: " + new_mode[:20])
    mid = str(mission_id or "").strip()
    doc = _load(state_dir)
    row = doc["routes"].get(mid)
    if not isinstance(row, dict):
        raise RouterError("unknown route")
    stamp = time.time() if now is None else float(now)
    prev = row.get("mode")
    if prev != new_mode:
        row["mode"] = new_mode
        row["override"] = new_mode
        row["reason"] = "user_switch"
        row["updated_at"] = stamp
        events = row.get("events") if isinstance(row.get("events"), list) else []
        events.append({"kind": "switch", "from": prev, "mode": new_mode,
                       "at": stamp})
        row["events"] = events[-MAX_EVENTS:]
        _save(state_dir, doc)
    return dict(row)


def record_event(mission_id: str, kind: str, state_dir, *,
                 now: float | None = None, **detail) -> dict | None:
    mid = str(mission_id or "").strip()
    doc = _load(state_dir)
    row = doc["routes"].get(mid)
    if not isinstance(row, dict):
        return None
    stamp = time.time() if now is None else float(now)
    event = {"kind": str(kind or "event")[:40],
             "mode": row.get("mode"), "at": stamp}
    for k, v in list(detail.items())[:4]:
        event[str(k)[:20]] = str(v)[:120]
    events = row.get("events") if isinstance(row.get("events"), list) else []
    events.append(event)
    row["events"] = events[-MAX_EVENTS:]
    row["updated_at"] = stamp
    _save(state_dir, doc)
    return dict(row)


def list_routes(state_dir) -> list[dict]:
    routes = _load(state_dir).get("routes", {})
    return [dict(v) for _, v in sorted(routes.items(),
            key=lambda kv: str(kv[0])) if isinstance(v, dict)]
