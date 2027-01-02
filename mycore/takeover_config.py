"""Desktop takeover preferences (SSOT Phase C E-SKY-12).

Small validated preference store for shortcuts, overlay visibility, focus
restore, auto/manual resume, capture privacy pause and step pacing. Lives in
state/computer/prefs.json (mode 0600); contains no secrets and never logs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FILE = "prefs.json"
HOTKEYS = ("Escape", "Ctrl+Shift+Escape", "F12", "Ctrl+Alt+Escape")
SPEED_MS = {"deliberate": 450, "balanced": 120, "fast": 25}
SPEEDS = tuple(SPEED_MS) + ("custom",)
DEFAULTS = {
    "emergency_stop_hotkey": "Escape",
    "show_overlay": False,   # production default: no takeover bar/glow; opt-in for testing
    "auto_resume": "manual",
    "action_speed": "balanced",
    "step_delay_ms": 120,
    "restore_focus": True,
    "privacy_pause": True,
    "capture_enabled": True,
    "max_steps": 20,
    "browser_visible": False,
    "assist_compact": "auto",
}


class ConfigError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _path(state_dir=None) -> Path:
    if state_dir is not None:
        base = Path(state_dir)
    else:
        from lib import profile_paths as pp
        base = pp.state_dir(Path(__file__).resolve().parent.parent)
    return base / "computer" / FILE


def _validate(patch: dict, base: dict) -> dict:
    if not isinstance(patch, dict):
        raise ConfigError("patch must be an object")
    out = dict(base)
    if "action_speed" in patch and "step_delay_ms" in patch:
        raise ConfigError("specify action_speed or step_delay_ms, not both")
    for key, val in patch.items():
        if key not in DEFAULTS:
            raise ConfigError(f"unknown key: {key}")
        if key == "action_speed":
            if val not in SPEED_MS:
                raise ConfigError("action_speed must be deliberate|balanced|fast")
            out["action_speed"] = val
            out["step_delay_ms"] = SPEED_MS[val]
        elif key == "emergency_stop_hotkey":
            if val not in HOTKEYS:
                raise ConfigError("emergency_stop_hotkey is not supported")
            out[key] = val
        elif key in ("show_overlay", "restore_focus", "privacy_pause",
                     "capture_enabled", "browser_visible"):
            if not isinstance(val, bool):
                raise ConfigError(f"{key} must be true|false")
            out[key] = val
        elif key == "auto_resume":
            if val not in ("manual", "auto"):
                raise ConfigError("auto_resume must be manual|auto")
            out[key] = val
        elif key == "assist_compact":
            if val not in ("auto", "manual", "off"):
                raise ConfigError("assist_compact must be auto|manual|off")
            out[key] = val
        elif key == "step_delay_ms":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 0 <= val <= 2000:
                raise ConfigError("step_delay_ms must be an integer in 0..2000")
            out[key] = val
            match = next((name for name, ms in SPEED_MS.items() if ms == val), "custom")
            out["action_speed"] = match
        elif key == "max_steps":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 1 <= val <= 100:
                raise ConfigError("max_steps must be an integer in 1..100")
            out[key] = val
    return out


def load(state_dir=None) -> dict:
    path = _path(state_dir)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    try:
        raw = doc if isinstance(doc, dict) else {}
        check = dict(raw)
        check.pop("action_speed", None)
        out = _validate(check, dict(DEFAULTS))
        out["action_speed"] = next(
            (name for name, ms in SPEED_MS.items()
             if ms == out.get("step_delay_ms")), "custom")
        return out
    except ConfigError:
        return dict(DEFAULTS)


def update(patch: dict, state_dir=None) -> dict:
    cur = load(state_dir)
    new = _validate(patch, cur)
    path = _path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps(new, ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return {"ok": True, "prefs": new}
