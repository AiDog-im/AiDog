"""mycore.desktop_cmd — plain-language desktop commands + two-step approvals.

Used by the Telegram `/computer` command (and testable without Telegram): the
owner types one short line on their phone; low-risk reads (status, process
list, screenshot) run directly, while high-risk input steps (coordinate mouse,
global keyboard/type, process kill) are filed as a one-use fleetplan and only
run after `/computer approve <plan_id>` (or `/computer reject <plan_id>`).

Pending steps live in `<state>/desktop_pending.json` (bounded, TTL 15 min) and
are removed on approve/reject so a plan cannot be replayed. English-only
source (repo i18n policy).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from lib import profile_paths as pp

REPO = Path(__file__).resolve().parent.parent
STATE_FILE = "desktop_pending.json"
TTL_S = 900
MAX_PENDING = 8


class CmdError(Exception):
    """A malformed /computer command, shown as a short sentence."""


def _path() -> Path:
    return pp.state_dir(REPO) / STATE_FILE


def _load() -> dict:
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _save(doc: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, p)


def _int(raw: object, label: str, lo: int, hi: int) -> int:
    try:
        v = int(str(raw))
    except (TypeError, ValueError):
        raise CmdError(f"{label} must be an integer") from None
    if not lo <= v <= hi:
        raise CmdError(f"{label} must be {lo}..{hi}")
    return v


def parse(arg: object) -> dict:
    """Map one `/computer ...` argument line to a structured action."""
    raw = str(arg or "").strip()
    if not raw or raw.lower() in ("status", "help", "?"):
        return {"verb": "status"}
    low = raw.lower()
    if low in ("on", "off"):
        return {"verb": "toggle", "key": "enabled", "value": low == "on"}
    if low.startswith("input "):
        rest = low[6:].strip()
        if rest in ("on", "off"):
            return {"verb": "toggle", "key": "input_enabled",
                    "value": rest == "on"}
        raise CmdError("use: /computer input on|off")
    if low == "narrate on":
        return {"verb": "toggle", "key": "narrate_alerts", "value": True}
    if low == "narrate off":
        return {"verb": "toggle", "key": "narrate_alerts", "value": False}
    if low in ("shot", "screenshot"):
        return {"verb": "shot"}
    if low in ("shots", "gallery"):
        return {"verb": "shots"}
    if low == "ocr":
        return {"verb": "ocr"}
    if low == "see" or low.startswith("see "):
        question = raw[3:].strip()
        if len(question) > 500:
            raise CmdError("question must be <= 500 characters")
        return {"verb": "see", "question": question}
    if low == "clear":
        return {"verb": "guide_clear"}
    if low == "backend" or low.startswith("backend "):
        sub = low[8:].strip()
        if sub in ("", "status", "check"):
            return {"verb": "backend_status"}
        if sub == "verify":
            return {"verb": "backend_verify"}
        if sub in ("on", "enable", "enabled"):
            return {"verb": "backend_enable"}
        if sub in ("off", "disable", "disabled"):
            return {"verb": "backend_disable"}
        if sub == "trust":
            return {"verb": "backend_trust"}
        if sub in ("install", "download", "upgrade"):
            return {"verb": "backend_install"}
        raise CmdError("use: /computer backend [status|verify|trust|on|off|install]")
    if low == "guide" or low.startswith("guide "):
        rest = raw[5:].strip()
        if not rest:
            raise CmdError("use: /computer guide <text> | at X Y [label] | "
                           "box X Y W H [label]")
        gparts = rest.split()
        head = gparts[0].lower()
        if head == "at":
            if len(gparts) < 3:
                raise CmdError("use: /computer guide at <x> <y> [label]")
            x = _int(gparts[1], "x", 0, 10000)
            y = _int(gparts[2], "y", 0, 10000)
            label = " ".join(gparts[3:]).strip()[:80]
            return {"verb": "guide_point", "x": x, "y": y, "label": label}
        if head == "box":
            if len(gparts) < 5:
                raise CmdError("use: /computer guide box <x> <y> <w> <h> [label]")
            x = _int(gparts[1], "x", 0, 10000)
            y = _int(gparts[2], "y", 0, 10000)
            w = _int(gparts[3], "w", 1, 10000)
            h = _int(gparts[4], "h", 1, 10000)
            label = " ".join(gparts[5:]).strip()[:80]
            return {"verb": "guide_box", "x": x, "y": y, "w": w, "h": h,
                    "label": label}
        if len(rest) > 200:
            raise CmdError("guide text must be <= 200 characters")
        return {"verb": "guide_text", "text": rest, "label": ""}
    parts = raw.split()
    verb = parts[0].lower()
    if verb in ("approve", "reject"):
        if len(parts) != 2:
            raise CmdError(f"use: /computer {verb} <plan_id>")
        return {"verb": verb, "plan_id": parts[1]}
    if verb == "click":
        if len(parts) not in (3, 4):
            raise CmdError("use: /computer click <x> <y> [left|right|double|middle]")
        x = _int(parts[1], "x", 0, 10000)
        y = _int(parts[2], "y", 0, 10000)
        kind = parts[3].lower() if len(parts) == 4 else "left"
        action = {"left": "click", "right": "right_click",
                  "double": "double_click", "middle": "middle_click"}.get(kind)
        if not action:
            raise CmdError("click button must be left|right|double|middle")
        return {"verb": "mouse", "action": action, "x": x, "y": y,
                "steps": [{"op": "mouse", "action": action, "x": x, "y": y}]}
    if verb == "move":
        if len(parts) != 3:
            raise CmdError("use: /computer move <x> <y>")
        x = _int(parts[1], "x", 0, 10000)
        y = _int(parts[2], "y", 0, 10000)
        return {"verb": "mouse", "action": "move", "x": x, "y": y,
                "steps": [{"op": "mouse", "action": "move", "x": x, "y": y}]}
    if verb == "scroll":
        if len(parts) not in (2, 4):
            raise CmdError("use: /computer scroll <delta> [x y]")
        delta = _int(parts[1], "delta", -1200, 1200)
        step = {"op": "mouse", "action": "scroll", "delta": delta}
        if len(parts) == 4:
            step["x"] = _int(parts[2], "x", 0, 10000)
            step["y"] = _int(parts[3], "y", 0, 10000)
        return {"verb": "mouse", "action": "scroll", "delta": delta,
                "steps": [step]}
    if verb in ("type", "say"):
        text = raw[len(parts[0]):].strip()
        if not text:
            raise CmdError("use: /computer type <text>")
        if len(text) > 500:
            raise CmdError("text must be <= 500 characters")
        return {"verb": "type", "text": text,
                "steps": [{"op": "type_text", "text": text}]}
    if verb == "key":
        combo = "".join(parts[1:])
        if not combo:
            raise CmdError("use: /computer key CTRL+S")
        from . import desktop_input as di
        try:
            di.parse_combo(combo)
        except di.InputError as e:
            raise CmdError(str(e)) from None
        return {"verb": "key", "combo": combo,
                "steps": [{"op": "key", "combo": combo}]}
    if verb == "kill":
        if len(parts) != 2:
            raise CmdError("use: /computer kill <pid>")
        pid = _int(parts[1], "pid", 5, 4194304)
        return {"verb": "kill", "pid": pid,
                "steps": [{"op": "process", "action": "kill", "pid": pid}]}
    if verb in ("procs", "ps", "processes"):
        flt = " ".join(parts[1:]).strip()
        return {"verb": "procs", "filter": flt,
                "steps": [{"op": "process", "action": "list", "limit": 200}]}
    raise CmdError("unknown /computer action — try /computer for help")


def _prune(doc: dict, now: float) -> dict:
    out = {}
    for pid, row in doc.items():
        if not isinstance(row, dict):
            continue
        if float(row.get("expires_at") or 0) > now:
            out[str(pid)] = row
    # keep newest at most MAX_PENDING
    rows = sorted(out.items(), key=lambda kv: float(kv[1].get("ts") or 0),
                  reverse=True)
    return dict(rows[:MAX_PENDING])


def _tracked_run(run, steps, **kw):
    """Mark the desktop assist state around one real batch (clear in finally)."""
    from . import computer_use as _cu
    _cu.assist_mark(True)
    try:
        return run(steps, **kw)
    finally:
        _cu.assist_mark(False)


def propose(spec: dict, *, cfg=None, executor=None,
            now: float | None = None, chat_id: int | None = None) -> dict:
    """Run a low-risk action, or file a high-risk step list for approval."""
    stamp = float(time.time() if now is None else now)
    from . import computer_use as cu
    steps = spec.get("steps") or []
    if not steps:
        return {"ok": False, "kind": "error", "error": "nothing to do"}
    run = executor or (lambda st, **kw: cu.execute_batch(st, **kw))
    cfg = cfg if cfg is not None else cu.read_settings()
    res = _tracked_run(run, steps, cfg=cfg)
    if not isinstance(res, dict):
        res = {"ok": False, "error": "bad_result"}
    if res.get("error") == "approval_required" and res.get("plan_id"):
        doc = _prune(_load(), stamp)
        plan_id = str(res["plan_id"])
        row = {"ts": stamp, "expires_at": stamp + TTL_S,
               "steps": steps, "summary": spec.get("verb") or "action"}
        if (isinstance(chat_id, int) and not isinstance(chat_id, bool)) \
                or (isinstance(chat_id, str)
                    and 1 <= len(chat_id) <= 200):
            row["chat"] = chat_id
        doc[plan_id] = row
        _save(doc)
        return {"ok": False, "kind": "approval_required", "plan_id": plan_id,
                "steps": steps, "summary": ", ".join(
                    str(s.get("op")) for s in steps)}
    if res.get("ok"):
        return {"ok": True, "kind": "done", "result": res, "steps": steps}
    return {"ok": False, "kind": "error",
            "error": str(res.get("error") or "failed"),
            "reason": str(res.get("reason") or ""), "result": res}


def approve(plan_id: object, *, cfg=None, executor=None,
            now: float | None = None, chat_id: int | None = None) -> dict:
    stamp = float(time.time() if now is None else now)
    pid = str(plan_id or "").strip()
    doc = _prune(_load(), stamp)
    row = doc.get(pid)
    if not row:
        return {"ok": False, "kind": "error", "error": "unknown_or_expired"}
    owner = row.get("chat")
    if chat_id is not None and owner is not None and owner != chat_id:
        return {"ok": False, "kind": "error", "error": "wrong_chat"}
    from . import computer_use as cu
    from . import fleetplan
    cfg = cfg if cfg is not None else cu.read_settings()
    run = executor or (lambda st, **kw: cu.execute_batch(st, **kw))
    preview = fleetplan.owner_preview(pid)
    if not preview:
        doc.pop(pid, None)
        _save(doc)
        return {"ok": False, "kind": "error", "error": "plan_unavailable"}
    decided, err = fleetplan.decide(pid, "approve", preview.get("digest") or "")
    if decided is None:
        return {"ok": False, "kind": "error", "error": err or "decide_failed"}
    doc.pop(pid, None)
    _save(doc)
    res = _tracked_run(run, row.get("steps") or [], approval=pid, cfg=cfg)
    if isinstance(res, dict) and res.get("ok"):
        return {"ok": True, "kind": "done", "result": res}
    return {"ok": False, "kind": "error",
            "error": str((res or {}).get("error") or "failed"),
            "result": res}


def reject(plan_id: object, *, now: float | None = None,
           chat_id: int | None = None) -> dict:
    stamp = float(time.time() if now is None else now)
    pid = str(plan_id or "").strip()
    doc = _prune(_load(), stamp)
    row = doc.get(pid)
    if not row:
        return {"ok": False, "kind": "error", "error": "unknown_or_expired"}
    owner = row.get("chat")
    if chat_id is not None and owner is not None and owner != chat_id:
        return {"ok": False, "kind": "error", "error": "wrong_chat"}
    from . import fleetplan
    fleetplan.decide(pid, "reject")
    doc.pop(pid, None)
    _save(doc)
    return {"ok": True, "kind": "rejected", "plan_id": pid}


def pending(now: float | None = None) -> list[dict]:
    stamp = float(time.time() if now is None else now)
    doc = _prune(_load(), stamp)
    out = []
    for pid, row in doc.items():
        out.append({"plan_id": pid, "summary": str(row.get("summary") or ""),
                    "steps": len(row.get("steps") or []),
                    "expires_in_sec": max(0, int(float(row.get("expires_at") or 0) - stamp))})
    return out


PRESS_PREFIX = "cp:"
_PLAN_ID_RE = __import__("re").compile(r"^[A-Za-z0-9_-]{4,64}$")


def press_data(plan_id: object, action: str) -> str:
    """Inline button callback_data for one pending desktop plan."""
    pid = str(plan_id or "").strip()
    if not _PLAN_ID_RE.match(pid) or action not in ("a", "r"):
        return ""
    return f"{PRESS_PREFIX}{pid}:{action}"


def parse_press(data: object) -> tuple[str, str] | None:
    """`cp:<plan_id>:<a|r>` -> (plan_id, action), or None when malformed."""
    raw = str(data or "")
    if not raw.startswith(PRESS_PREFIX):
        return None
    rest = raw[len(PRESS_PREFIX):]
    pid, sep, act = rest.rpartition(":")
    if not sep or act not in ("a", "r") or not _PLAN_ID_RE.match(pid):
        return None
    return pid, act


def pending_row(plan_id: object, *, now: float | None = None) -> dict | None:
    """Read one pending row (no steps payload returned to callers)."""
    stamp = float(time.time() if now is None else now)
    doc = _prune(_load(), stamp)
    row = doc.get(str(plan_id or "").strip())
    if not row:
        return None
    return {"plan_id": str(plan_id), "chat": row.get("chat"),
            "summary": str(row.get("summary") or ""),
            "expires_at": row.get("expires_at")}
