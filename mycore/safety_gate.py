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
        return {"allow": True, "risk": "medium", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("scroll", "wait", "screenshot", "move"):
        return {"allow": True, "risk": "low", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    if kind in ("launch_app", "focus_app"):
        app = str(action.get("app") or action.get("name") or "").strip()
        if not re.match(r"^[A-Za-z0-9 ._+-]{1,64}$", app):
            return {"allow": False, "risk": "medium", "requires_approval": False,
                    "reason": "bad_app_name", "sensitive": False}
        return {"allow": True, "risk": "low", "requires_approval": False,
                "reason": "ok", "sensitive": False}
    return {"allow": False, "risk": "high", "requires_approval": False,
            "reason": "unsupported_action", "sensitive": False}
