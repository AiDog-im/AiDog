"""Real-time safety gate for desktop actions (SSOT Phase C E-SKY-8/11).

Evaluates one action against the current observation before injection:
sensitive surfaces and secret fields are never operated automatically,
stale observations are refused, destructive shortcuts require explicit
approval, and optional app allow-lists are enforced. Returns a small typed
verdict (no raw typed text in the result). English source.
"""
from __future__ import annotations

import re

BLOCKED_KINDS = ("seed", "private_key", "export_password", "clipboard_read")
DESTRUCTIVE_COMBOS = ("alt+f4", "cmd+q", "ctrl+q", "shift+delete", "ctrl+delete",
                      "cmd+delete", "cmd+alt+escape", "ctrl+alt+delete")
SECRET_FIELD_WORDS = ("password", "passwd", "secret", "pin", "cvv", "otp",
                      "passcode", "recovery code", "private key", "seed phrase")
_SECRET_ROLE = {"password", "passwd", "secret", "pin", "cvv", "otp"}


def _combo_norm(combo) -> str:
    parts = [p.strip().lower() for p in str(combo or "").split("+") if p.strip()]
    order = {"ctrl": 0, "cmd": 0, "meta": 0, "alt": 1, "shift": 2}
    parts.sort(key=lambda p: (order.get(p, 3), p))
    return "+".join(parts)


def _secret_field(obs: dict) -> bool:
    if obs.get("secure_input") is True or obs.get("password_field") is True:
        return True
    role = str(obs.get("focus_role") or "").lower()
    if role in _SECRET_ROLE:
        return True
    name = str(obs.get("focus_name") or "").lower()
    if any(w in name for w in SECRET_FIELD_WORDS):
        return True
    for row in (obs.get("elements") or [])[:80]:
        if not isinstance(row, dict):
            continue
        r = str(row.get("role") or "").lower()
        n = str(row.get("name") or "").lower()
        if r in _SECRET_ROLE or any(w in n for w in SECRET_FIELD_WORDS):
            if row.get("focused") is True:
                return True
    return False


# Labels that make a click consequential. A model's own opinion is not
# consulted here; local rules only add a confirmation, never remove one.
_RISKY_LABELS = (
    "send", "submit", "delete", "remove", "erase", "discard", "pay",
    "purchase", "buy", "checkout", "place order", "transfer", "subscribe",
    "call", "dial", "sign out", "log out", "uninstall", "format", "authorize",
    "approve", "confirm", "shut down", "restart", "quit", "close",
    "\u53d1\u9001", "\u53d1\u51fa", "\u53d1\u5e03", "\u63d0\u4ea4",
    "\u5220\u9664", "\u79fb\u9664", "\u6e05\u7a7a", "\u6e05\u9664",
    "\u4e22\u5f03", "\u4ed8\u6b3e", "\u652f\u4ed8", "\u8d2d\u4e70",
    "\u4e0b\u5355", "\u7ed3\u7b97", "\u8f6c\u8d26", "\u5145\u503c",
    "\u8ba2\u9605", "\u62e8\u6253", "\u6ce8\u9500", "\u9000\u51fa\u767b\u5f55",
    "\u5378\u8f7d", "\u683c\u5f0f\u5316", "\u6388\u6743", "\u540c\u610f",
    "\u786e\u8ba4", "\u5173\u673a", "\u91cd\u542f", "\u9000\u51fa",
    "\u5173\u95ed", "\u786e\u5b9a",
)
_HARMLESS_LABELS = ("\u53d6\u6d88", "\u64a4\u9500", "cancel", "undo",
                    "formatting", "information", "callback")
_TEXT_ROLES = ("edit", "document", "combo", "textfield", "textarea", "searchbox")


def _norm_label(text: object) -> str:
    return " ".join(str(text or "").lower().split())


def _risky_label(name: object) -> bool:
    n = _norm_label(name)
    if not n:
        return False
    for h in _HARMLESS_LABELS:
        n = n.replace(h, " ")
    for w in _RISKY_LABELS:
        if w in n:
            if w.isascii():
                if re.search(r"(?:^|[^a-z])" + re.escape(w) + r"(?:[^a-z]|$)", n):
                    return True
            else:
                return True
    return False


def _element_at(obs: dict, x: int, y: int):
    rows = obs.get("elements") or obs.get("rows") or []
    best = None
    best_key = None
    for row in rows[:120]:
        if not isinstance(row, dict):
            continue
        role = str(row.get("role") or "")
        name = str(row.get("name") or "")
        if not role and not name:
            continue
        rect = row.get("rect")
        if isinstance(rect, dict):
            try:
                rx, ry = int(rect["x"]), int(rect["y"])
                rw, rh = int(rect["w"]), int(rect["h"])
            except (KeyError, TypeError, ValueError):
                rx = ry = rw = rh = 0
            if rw > 0 and rh > 0 and rx <= x <= rx + rw and ry <= y <= ry + rh:
                key = (rw * rh, abs(x - (rx + rw // 2)) + abs(y - (ry + rh // 2)))
                if best_key is None or key < best_key:
                    best, best_key = row, key
                continue
        cx, cy = row.get("x"), row.get("y")
        if isinstance(cx, bool) or isinstance(cy, bool):
            continue
        if isinstance(cx, int) and isinstance(cy, int):
            dist = abs(x - cx) + abs(y - cy)
            if dist <= 18 and (best_key is None or (dist, 0) < best_key):
                best, best_key = row, (dist, 0)
    return best


def _focused_value(obs: dict):
    fv = obs.get("focus_value")
    if isinstance(fv, str):
        return fv
    rows = obs.get("elements") or obs.get("rows") or []
    for row in rows[:120]:
        if not isinstance(row, dict) or row.get("focused") is not True:
            continue
        role = str(row.get("role") or "").lower()
        if role and role not in _TEXT_ROLES and "value" not in row:
            continue
        val = row.get("value")
        return str(val) if isinstance(val, str) else ""
    return None


def _text_verdict(action: dict, text: str, obs: dict, approved: bool):
    fv = _focused_value(obs)
    if fv is None or not fv.strip():
        return None
    if fv.strip() == str(text or "").strip():
        return None
    if action.get("replace") is True:
        if approved:
            return {"allow": True, "risk": "high", "requires_approval": True,
                    "reason": "approved", "sensitive": False}
        return {"allow": False, "risk": "high", "requires_approval": True,
                "reason": "overwrite_text", "sensitive": False}
    return {"allow": False, "risk": "medium", "requires_approval": False,
            "reason": "text_field_not_empty", "sensitive": False}


def evaluate_action(action, obs, *, policy=None, approved: bool = False) -> dict:
    if not isinstance(action, dict) or not isinstance(obs, dict):
        return {"allow": False, "risk": "high", "requires_approval": False,
                "reason": "bad_input", "sensitive": False}
    policy = policy if isinstance(policy, dict) else {}
    kind = str(action.get("kind") or action.get("type") or "click")
    if kind in BLOCKED_KINDS:
        return {"allow": False, "risk": "high", "requires_approval": False,
                "reason": "blocked_kind", "sensitive": False}
    from mycore import computer_loop as cl
    bad = cl.sensitive_surface(obs)
    if bad:
        return {"allow": False, "risk": "high", "requires_approval": False,
                "reason": "sensitive_surface", "sensitive": True}
    if action.get("observation_id") or action.get("epoch"):
        if (str(action.get("observation_id") or "") != str(obs.get("id") or "")
                or int(action.get("epoch") or 0) != int(obs.get("epoch") or 0)):
            return {"allow": False, "risk": "high", "requires_approval": False,
                    "reason": "stale_observation", "sensitive": False}
    allowed_apps = policy.get("allowed_apps")
    if isinstance(allowed_apps, list) and allowed_apps:
        window = str(obs.get("window") or obs.get("app") or "").lower()
        if not any(str(a).lower() in window for a in allowed_apps):
            return {"allow": False, "risk": "high", "requires_approval": False,
                    "reason": "app_not_allowed", "sensitive": False}
    if kind in ("text", "type"):
        if _secret_field(obs):
            return {"allow": False, "risk": "high", "requires_approval": False,
                    "reason": "secret_field_blocked", "sensitive": True}
        text = action.get("text")
        if not isinstance(text, str) or not text:
            return {"allow": False, "risk": "medium", "requires_approval": False,
                    "reason": "bad_text", "sensitive": False}
        tv = _text_verdict(action, text, obs, approved)
        if tv is not None:
            return tv
        return {"allow": True, "risk": "medium", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("activate", "setvalue"):
        role = str(action.get("role") or "")
        name = str(action.get("name") or "")
        if not role or not name:
            return {"allow": False, "risk": "medium", "requires_approval": False,
                    "reason": "control_target_required", "sensitive": False}
        rows = obs.get("elements") or obs.get("rows") or []
        found = None
        for row in rows[:120]:
            if not isinstance(row, dict):
                continue
            if (str(row.get("role") or "").lower() == role.lower()
                    and str(row.get("name") or "") == name):
                found = row
                break
        if found is None:
            return {"allow": False, "risk": "medium", "requires_approval": False,
                    "reason": "stale_target", "sensitive": False}
        rlow = role.lower()
        nlow = name.lower()
        if rlow in _SECRET_ROLE or any(w in nlow for w in SECRET_FIELD_WORDS):
            return {"allow": False, "risk": "high", "requires_approval": False,
                    "reason": "secret_field_blocked", "sensitive": True}
        if kind == "activate":
            if _risky_label(name):
                if approved:
                    return {"allow": True, "risk": "high",
                            "requires_approval": True,
                            "reason": "approved", "sensitive": False}
                return {"allow": False, "risk": "high",
                        "requires_approval": True,
                        "reason": "risky_click", "sensitive": False}
            return {"allow": True, "risk": "low", "requires_approval": False,
                    "reason": "ok", "sensitive": False}
        value = action.get("value")
        if not isinstance(value, str) or not value or len(value) > 200:
            return {"allow": False, "risk": "medium",
                    "requires_approval": False,
                    "reason": "bad_value", "sensitive": False}
        fv = str(found.get("value") or "")
        if fv.strip() and fv.strip() != value.strip():
            if approved:
                return {"allow": True, "risk": "high",
                        "requires_approval": True,
                        "reason": "approved", "sensitive": False}
            return {"allow": False, "risk": "high",
                    "requires_approval": True,
                    "reason": "overwrite_text", "sensitive": False}
        return {"allow": True, "risk": "medium", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("click", "double_click", "right_click", "middle_click", "drag"):
        for key in ("x", "y"):
            v = action.get(key)
            if isinstance(v, bool) or not isinstance(v, int):
                return {"allow": False, "risk": "medium", "requires_approval": False,
                        "reason": "bad_coordinates", "sensitive": False}
        w = obs.get("screen_width")
        h = obs.get("screen_height")
        if isinstance(w, int) and isinstance(h, int):
            if not (0 <= action["x"] < w and 0 <= action["y"] < h):
                return {"allow": False, "risk": "medium", "requires_approval": False,
                        "reason": "outside_screen", "sensitive": False}
        target = _element_at(obs, action["x"], action["y"])
        if target:
            trole = str(target.get("role") or "").lower()
            tname = str(target.get("name") or "")
            if trole in _SECRET_ROLE or any(
                    w in tname.lower() for w in SECRET_FIELD_WORDS):
                return {"allow": False, "risk": "high",
                        "requires_approval": False,
                        "reason": "secret_field_blocked", "sensitive": True}
            if _risky_label(tname):
                if approved:
                    return {"allow": True, "risk": "high",
                            "requires_approval": True,
                            "reason": "approved", "sensitive": False}
                return {"allow": False, "risk": "high",
                        "requires_approval": True,
                        "reason": "risky_click", "sensitive": False}
        return {"allow": True, "risk": "medium", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind == "key":
        combo = _combo_norm(action.get("combo"))
        if combo in {_combo_norm(c) for c in DESTRUCTIVE_COMBOS}:
            if not approved:
                return {"allow": False, "risk": "high", "requires_approval": True,
                        "reason": "approval_required", "sensitive": False}
            return {"allow": True, "risk": "high", "requires_approval": True,
                    "reason": "approved", "sensitive": False}
        return {"allow": True, "risk": "low", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind == "browser_open":
        url = str(action.get("url") or "")
        if not (url.startswith("http://") or url.startswith("https://")):
            return {"allow": False, "risk": "high", "requires_approval": False,
                    "reason": "bad_browser_url", "sensitive": False}
        if len(url) > 2000:
            return {"allow": False, "risk": "medium", "requires_approval": False,
                    "reason": "bad_browser_url", "sensitive": False}
        return {"allow": True, "risk": "low", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("clipboard_write", "copy_then_paste"):
        if _secret_field(obs):
            return {"allow": False, "risk": "high", "requires_approval": False,
                    "reason": "secret_field_blocked", "sensitive": True}
        if kind == "copy_then_paste":
            text = action.get("text")
            if isinstance(text, str) and text:
                tv = _text_verdict(action, text, obs, approved)
                if tv is not None:
                    return tv
        return {"allow": True, "risk": "medium", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("scroll", "wait", "screenshot", "move"):
        return {"allow": True, "risk": "low", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("launch_app", "focus_app"):
        app = str(action.get("app") or action.get("name") or "").strip()
        if not re.match(r"^[A-Za-z0-9 ._+\-\u4e00-\u9fff]{1,64}$", app):
            return {"allow": False, "risk": "medium", "requires_approval": False,
                    "reason": "bad_app_name", "sensitive": False}
        return {"allow": True, "risk": "low", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    return {"allow": False, "risk": "high", "requires_approval": False,
            "reason": "unsupported_action", "sensitive": False}
