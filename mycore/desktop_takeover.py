"""Real desktop adapter for the takeover runtime (SSOT Phase C E-SKY-1/8).

Bridges `mycore.computer_loop.TakeoverJob` to the existing desktop_input /
eyes / screensense primitives with:
  * local screenshot capture hashed into each observation (never logged raw);
  * coordinate mouse actions, global key combos, text typing, scrolling,
    drag callback, app focus/launch and focus restore;
  * cancellation via `desktop_input.release_inputs()` (best effort) and a
    generation flag checked before every injection;
  * input-marker based human-activity detection (no keystroke content read);
  * fail-closed when a backend is unavailable.

All side-effect functions are injectable for tests. English source.
"""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from mycore import computer_loop as loop


class AdapterError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


APP_NAME_RE = re.compile(r"^[A-Za-z0-9 ._+-]{1,64}$")


def _default_observe():
    from mycore import eyes
    from mycore import desktop_input as di
    shot = di.screenshot()
    digest = ""
    p = Path(str(shot.get("path") or ""))
    if p.is_file():
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
    window = ""
    title = ""
    elements = []
    look_why = ""
    try:
        import sys as _sys
        if _sys.platform.lower().startswith("darwin"):
            from mycore import macdesktop as _md
            facts = _md.look(window="", limit=60)
        else:
            facts = eyes.look(limit=60)
        window = str(facts.get("window") or "")
        title = window
        rows = facts.get("rows") if isinstance(facts, dict) else []
        if isinstance(rows, list):
            elements = [{"role": str(r.get("role") or ""),
                         "name": str(r.get("name") or "")[:120]}
                        for r in rows[:80] if isinstance(r, dict)]
    except Exception as e:  # noqa: BLE001 — screenshot-only observation stays usable
        look_why = type(e).__name__
    return {"window": window, "title": title, "elements": elements,
            "screenshot_digest": digest, "shot_bytes": int(shot.get("bytes") or 0),
            "screenshot_path": str(p) if p.is_file() else "",
            "look_note": look_why}


def _default_mouse(action, x=None, y=None, delta=0):
    from mycore import desktop_input as di
    return di.mouse(action, x, y, delta=int(delta or 0))


def _default_keyboard(kind, text=None, combo=None):
    from mycore import desktop_input as di
    if kind == "type":
        return di.keyboard("type", text=text)
    return di.keyboard("key", combo=combo)


def _default_release():
    from mycore import desktop_input as di
    return di.release_inputs()


def _default_input_marker():
    from mycore import desktop_input as di
    return di.input_marker()


def _default_launch(app_name: str) -> dict:
    """Start an app (or focus the running instance) using the OS launcher."""
    name = str(app_name or "").strip()
    if not APP_NAME_RE.match(name):
        raise AdapterError("bad_app_name")
    from mycore import desktop_input as di
    plat = di._platform()
    if plat == "windows":
        script = (
            "Start-Process $env:AIDOG_APP_NAME; Start-Sleep -Milliseconds 300; "
            "'DONE'"
        )
        rc, out, err = di._ps(di._encoded(script),
                              {**di._env(), "AIDOG_APP_NAME": name})
        if rc != 0 or "DONE" not in out:
            raise AdapterError("app_launch_failed")
        return {"ok": True, "done": True, "app": name, "launched": True}
    if plat == "macos":
        rc, out, err = di._run(["open", "-a", name], env=di._env())
        if rc != 0:
            raise AdapterError("app_launch_failed")
        return {"ok": True, "done": True, "app": name, "launched": True}
    raise AdapterError("platform_unavailable")


def _default_focus(app_name: str) -> dict:
    name = str(app_name or "").strip()
    if not APP_NAME_RE.match(name):
        raise AdapterError("bad_app_name")
    from mycore import desktop_input as di
    plat = di._platform()
    if plat == "windows":
        script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "if ($ws.AppActivate($env:AIDOG_APP_NAME)) { 'DONE' } else { 'FAIL' }"
        )
        rc, out, err = di._ps(di._encoded(script),
                              {**di._env(), "AIDOG_APP_NAME": name})
        if rc != 0 or "DONE" not in out:
            raise AdapterError("app_not_found")
        return {"ok": True, "done": True, "app": name}
    if plat == "macos":
        rc, out, err = di._run(["open", "-a", name], env=di._env())
        if rc != 0:
            raise AdapterError("app_not_found")
        return {"ok": True, "done": True, "app": name}
    raise AdapterError("platform_unavailable")


class DesktopAdapter:
    """Adapter passed to TakeoverJob.run()."""

    def __init__(self, *, observe_fn=None, mouse_fn=None, keyboard_fn=None,
                 drag_fn=None, focus_fn=None, launch_fn=None, release_fn=None,
                 marker_fn=None, sleep_fn=None, now=None, max_drag_px=2000,
                 clipboard_fn=None, clipboard_read_fn=None, browser_fn=None):
        self._observe = observe_fn or _default_observe
        self._mouse = mouse_fn or _default_mouse
        self._keyboard = keyboard_fn or _default_keyboard
        self._drag = drag_fn
        self._clipboard = clipboard_fn
        self._clipboard_read = clipboard_read_fn
        self._browser = browser_fn
        self._focus = focus_fn or _default_focus
        self._launch = launch_fn or _default_launch
        self._release = release_fn or _default_release
        self._marker = marker_fn or _default_input_marker
        self._sleep = sleep_fn or time.sleep
        self._now = now or time.time
        self.max_drag_px = int(max_drag_px)
        self.generation = 0
        self.calls: list[dict] = []
        self.released = 0
        self.self_marker = None

    # ------------------------------------------------------------ sensing --
    def observe(self) -> dict:
        obs = self._observe()
        if not isinstance(obs, dict):
            raise AdapterError("bad_observation")
        out = dict(obs)
        out.setdefault("window", "")
        out.setdefault("title", out.get("window", ""))
        out.setdefault("elements", [])
        out.setdefault("screenshot_digest", "")
        return out

    def marker(self):
        try:
            return self._marker()
        except Exception:  # noqa: BLE001
            return None

    def human_input_since(self, marker) -> bool:
        """True when the last physical input is newer than our own marker."""
        if marker is None:
            return False
        now_mark = self.marker()
        if now_mark is None:
            return False
        return float(now_mark) > float(marker) + 0.02

    # ------------------------------------------------------------- acting --
    def _guard(self):
        if self.generation < 0:
            raise AdapterError("cancelled")

    def act(self, action: dict) -> dict:
        self._guard()
        kind = str(action.get("kind") or action.get("type") or "click")
        self.calls.append({"kind": kind, "epoch": action.get("epoch")})
        if kind == "click":
            return self._mouse("click", _xy(action))
        if kind == "double_click":
            return self._mouse("double_click", _xy(action))
        if kind == "right_click":
            return self._mouse("right_click", _xy(action))
        if kind == "middle_click":
            return self._mouse("middle_click", _xy(action))
        if kind == "scroll":
            x, y = action.get("x"), action.get("y")
            return self._mouse("scroll", x, y, int(action.get("delta") or 0))
        if kind == "key":
            return self._keyboard("key", combo=action.get("combo"))
        if kind == "text":
            text = action.get("text")
            if not isinstance(text, str) or len(text) > 4000:
                raise AdapterError("bad_text")
            return self._keyboard("type", text=text)
        if kind == "move":
            return self._mouse("move", _xy(action))
        if kind == "drag":
            if not callable(self._drag):
                raise AdapterError("drag_unavailable")
            x1, y1 = _xy(action)
            x2 = int(action.get("x2", x1))
            y2 = int(action.get("y2", y1))
            if abs(x2 - x1) > self.max_drag_px or abs(y2 - y1) > self.max_drag_px:
                raise AdapterError("drag_too_far")
            return self._drag(x1, y1, x2, y2,
                              duration_ms=int(action.get("duration_ms") or 300))
        if kind == "focus_app":
            return self._focus(str(action.get("app") or action.get("name") or ""))
        if kind == "launch_app":
            return self._launch(str(action.get("app") or action.get("name") or ""))
        if kind == "wait":
            ms = int(action.get("ms") or 200)
            self._sleep(max(0, min(ms, 5000)) / 1000.0)
            return {"ok": True, "waited_ms": ms}
        if kind == "screenshot":
            shot = self.observe()
            return {"ok": True, "screenshot_digest": shot.get("screenshot_digest", "")}
        if kind == "clipboard_write":
            text = action.get("text")
            if not isinstance(text, str) or len(text) > 20000:
                raise AdapterError("bad_text")
            if callable(self._clipboard):
                return self._clipboard(text)
            from mycore import desktop_input as di
            return di.clipboard_write(text)
        if kind == "browser_open":
            url = action.get("url")
            if callable(self._browser):
                res = self._browser(url)
            else:
                from mycore import browser as _br
                u = _br._check_url(url)
                res = _br.open_url(u)
            return {"ok": True, "browser": str(res or "")}
        if kind == "copy_then_paste":
            text = action.get("text")
            if not isinstance(text, str) or not text or len(text) > 20000:
                raise AdapterError("bad_text")
            from mycore import desktop_input as di
            out = (self._clipboard(text) if callable(self._clipboard)
                   else di.clipboard_write(text))
            return {"ok": True, "pasted": self._keyboard(
                "key", combo=action.get("paste_combo") or "Ctrl+V"),
                "clipboard_chars": len(text)}
        raise AdapterError("unsupported_action")

    def note_action_done(self) -> None:
        """Remember the OS input timestamp right after our own synthetic act."""
        try:
            self.self_marker = self.marker()
        except Exception:  # noqa: BLE001
            self.self_marker = None

    def verify_action(self, action: dict, obs: dict, result) -> bool:
        if not isinstance(result, dict) or result.get("ok") is not True:
            return False
        kind = str(action.get("kind") or "click")
        if kind in ("click", "double_click", "right_click", "middle_click", "drag"):
            return bool(obs.get("window") or obs.get("screenshot_digest"))
        return True

    def cancel_injections(self) -> dict:
        self.generation += 1
        self.released += 1
        try:
            out = self._release()
        except Exception:  # noqa: BLE001
            out = {"ok": False}
        return out if isinstance(out, dict) else {"ok": True}

    def restore_focus(self, window: str) -> dict:
        name = str(window or "").strip()
        if not name or not APP_NAME_RE.match(name):
            return {"ok": False}
        return self._focus(name)


def _xy(action: dict):
    from mycore import desktop_input as di
    return di._coords({"x": action.get("x"), "y": action.get("y")})


def preflight() -> dict:
    """Capability report for a takeover start (read-only, no injection)."""
    from mycore import desktop_input as di
    from mycore import eyes
    cap = di.capability()
    import sys as _sys
    if _sys.platform.lower().startswith("darwin"):
        from mycore import macdesktop as _md
        probe = _md.probe()
    else:
        probe = eyes.probe() if hasattr(eyes, "probe") else {}
    marker_ok = False
    try:
        marker_ok = di.input_marker() is not None
    except Exception:  # noqa: BLE001
        marker_ok = False
    return {"ok": bool(cap.get("available")), "platform": cap.get("platform", ""),
            "backend": cap.get("backend", ""), "why": cap.get("why", ""),
            "takeover": bool(cap.get("takeover")), "input_marker": marker_ok,
            "eyes": bool((probe or {}).get("available")) if isinstance(probe, dict) else False}
