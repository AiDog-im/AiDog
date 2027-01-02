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


APP_NAME_RE = re.compile(r"^[A-Za-z0-9 ._+\-\u4e00-\u9fff]{1,64}$")


def _default_observe():
    from mycore import eyes
    from mycore import desktop_input as di
    window = ""
    title = ""
    app_name = ""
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
        app_name = str(facts.get("app") or "")
        rows = facts.get("elements") if isinstance(facts, dict) else []
        if not rows and isinstance(facts, dict):
            rows = facts.get("rows")
        if isinstance(rows, list):
            for r in rows[:80]:
                if not isinstance(r, dict):
                    continue
                row = {"role": str(r.get("role") or ""),
                       "name": str(r.get("name") or "")[:120]}
                if isinstance(r.get("x"), int) and isinstance(r.get("y"), int):
                    row["x"] = r["x"]
                    row["y"] = r["y"]
                if isinstance(r.get("rect"), dict):
                    row["rect"] = r["rect"]
                if isinstance(r.get("value"), str) and r["value"]:
                    row["value"] = r["value"][:160]
                if r.get("focused") is True:
                    row["focused"] = True
                elements.append(row)
    except Exception as e:  # noqa: BLE001 — screenshot-only observation stays usable
        look_why = type(e).__name__
    windows = []
    try:
        if isinstance(facts, dict):
            windows = [str(w)[:120] for w in (facts.get("windows") or [])[:20]]
    except Exception:  # noqa: BLE001
        windows = []
    shot = {}
    digest = ""
    shot_why = ""
    # Password managers / banking / system security surfaces must not leak a
    # screenshot to the model: skip capture entirely when the window is
    # sensitive before writing anything.
    if loop.sensitive_surface({"window": window, "title": title,
                               "app": app_name}):
        shot_why = "sensitive_surface_omitted"
    else:
        try:
            shot = di.screenshot() or {}
        except Exception as e:  # noqa: BLE001 — AX tree can still drive a task
            shot_why = type(e).__name__
    p = Path(str(shot.get("path") or ""))
    if p.is_file():
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
    sw, sh = shot.get("width"), shot.get("height")
    if not (sw and sh):
        try:
            import sys as _sys
            if _sys.platform.lower().startswith("darwin"):
                from mycore import macdesktop as _md
                dims = _md.screen_size()
                if dims:
                    sw, sh = dims
        except Exception:  # noqa: BLE001
            pass
    return {"window": window, "title": title, "app": app_name,
            "elements": elements,
            "windows": windows,
            "screenshot_digest": digest, "shot_bytes": int(shot.get("bytes") or 0),
            "screenshot_path": str(p) if p.is_file() else "",
            "screen_width": sw,
            "screen_height": sh,
            "shot_note": shot_why,
            "look_note": look_why}


def _open_system_browser(url: str) -> str:
    """Open a validated URL in the user's default browser (no Playwright)."""
    import webbrowser
    from mycore import desktop_input as di
    plat = di._platform()
    try:
        if plat == "macos":
            rc, out, err = di._run(["open", url], env=di._env())
            if rc == 0:
                return "system-browser"
            raise AdapterError("browser_open_failed")
        if plat == "windows":
            ok = webbrowser.open(url, new=2)
            if ok:
                return "system-browser"
        ok = webbrowser.open(url, new=2)
        if ok:
            return "system-browser"
    except AdapterError:
        raise
    except Exception:  # noqa: BLE001
        pass
    raise AdapterError("browser_open_failed")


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
    from mycore import desktop_input as di
    plat = di._platform()
    try:
        from mycore import reflex as _rfx
        name = _rfx.resolve_app_name(name, platform=plat)
    except Exception:  # noqa: BLE001
        pass
    if not APP_NAME_RE.match(name):
        raise AdapterError("bad_app_name")
    if plat == "windows":
        script = (
            "$n = $env:AIDOG_APP_NAME; $ok = $false; "
            "try { Start-Process -FilePath $n -ErrorAction Stop; $ok = $true } catch {} "
            "if (-not $ok) { "
            "  $roots = @(($env:APPDATA + '\\Microsoft\\Windows\\Start Menu\\Programs'), "
            "             ($env:ProgramData + '\\Microsoft\\Windows\\Start Menu\\Programs')); "
            "  $hits = @(); foreach ($r in $roots) { if (Test-Path $r) { "
            "    $hits += Get-ChildItem -Path $r -Recurse -Filter *.lnk -ErrorAction SilentlyContinue | "
            "             Where-Object { $_.BaseName -like ('*' + $n + '*') } } } "
            "  $bad = '(?i)(uninstall|unins|remove|repair|\u5378\u8f7d|\u4fee\u590d|\u5220\u9664)'; "
            "  $valid = @($hits | Where-Object { $_.BaseName -notmatch $bad -and $_.FullName -notmatch $bad }); "
            "  $exact = @($valid | Where-Object { $_.BaseName -ieq $n }); "
            "  $pick = $null; "
            "  if ($exact.Count -gt 0) { $pick = $exact[0] } "
            "  elseif ($valid.Count -gt 0) { $pick = $valid[0] } "
            "  if ($pick -ne $null) { "
            "    try { Start-Process -FilePath $pick.FullName -ErrorAction Stop; $ok = $true } catch {} "
            "  } "
            "}; if ($ok) { Start-Sleep -Milliseconds 300; 'DONE' } else { 'FAIL' }"
        )
        rc, out, err = di._ps(di._encoded(script),
                              {**di._env(), "AIDOG_APP_NAME": name})
        if rc != 0:
            raise AdapterError("app_launch_failed")
        if "DONE" not in out:
            raise AdapterError("app_not_found" if "FAIL" in out
                               else "app_launch_failed")
        return {"ok": True, "done": True, "app": name, "launched": True}
    if plat == "macos":
        rc, out, err = di._run(["open", "-a", name], env=di._env())
        if rc != 0:
            raise AdapterError("app_launch_failed")
        return {"ok": True, "done": True, "app": name, "launched": True}
    raise AdapterError("platform_unavailable")


def _default_focus(app_name: str) -> dict:
    name = str(app_name or "").strip()
    from mycore import desktop_input as di
    plat = di._platform()
    try:
        from mycore import reflex as _rfx
        name = _rfx.resolve_app_name(name, platform=plat)
    except Exception:  # noqa: BLE001
        pass
    if not APP_NAME_RE.match(name):
        raise AdapterError("bad_app_name")
    if plat == "windows":
        script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$n = $env:AIDOG_APP_NAME; "
            "$p = Get-Process | Where-Object { $_.MainWindowTitle -and "
            "$_.MainWindowTitle -like ('*' + $n + '*') } | Select-Object -First 1; "
            "if ($p -and $ws.AppActivate([int]$p.Id)) { 'DONE' } "
            "elseif ($ws.AppActivate($n)) { 'DONE' } else { 'FAIL' }"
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
        self._last_window = str(out.get("window") or "")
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
        if kind in ("activate", "setvalue"):
            return self._control(action)
        if kind == "click":
            x, y = _xy(action)
            return self._mouse("click", x, y)
        if kind == "double_click":
            x, y = _xy(action)
            return self._mouse("double_click", x, y)
        if kind == "right_click":
            x, y = _xy(action)
            return self._mouse("right_click", x, y)
        if kind == "middle_click":
            x, y = _xy(action)
            return self._mouse("middle_click", x, y)
        if kind == "scroll":
            x, y = action.get("x"), action.get("y")
            return self._mouse("scroll", x, y, int(action.get("delta") or 0))
        if kind == "key":
            return self._keyboard("key", combo=action.get("combo"))
        if kind == "text":
            text = action.get("text")
            if not isinstance(text, str) or len(text) > 4000:
                raise AdapterError("bad_text")
            if action.get("replace") is True:
                from mycore import desktop_input as di
                combo = "Cmd+A" if di._platform() == "macos" else "Ctrl+A"
                self._keyboard("key", combo=combo)
            return self._keyboard("type", text=text)
        if kind == "move":
            x, y = _xy(action)
            return self._mouse("move", x, y)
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
                res = _open_system_browser(u)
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

    def _control(self, action: dict) -> dict:
        kind = str(action.get("kind") or "activate")
        role = str(action.get("role") or "")
        name = str(action.get("name") or "")
        if not role or not name:
            raise AdapterError("control_target_required")
        verb = "setvalue" if kind == "setvalue" else "activate"
        value = action.get("value") if verb == "setvalue" else None
        if verb == "setvalue":
            if not isinstance(value, str) or not value or len(value) > 200:
                raise AdapterError("bad_value")
        win = str(action.get("window") or getattr(self, "_last_window", "") or "")
        from mycore import desktop_input as di
        res: dict = {}
        try:
            if di._platform() == "macos":
                from mycore import macdesktop as _md
                res = _md.act(win, role, name, verb=verb, value=value, yes=True)
            else:
                from mycore import eyes
                res = eyes.act(window=win, role=role, name=name, verb=verb,
                               value=value, yes=True)
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "error": type(e).__name__}
        if res.get("ok") and res.get("done"):
            return {"ok": True, "done": True, "via": "ax", "role": role,
                    "name": name}
        err = str(res.get("error") or "control_failed")
        x, y = action.get("x"), action.get("y")
        if (kind == "activate" and err in ("no_pattern", "no_action")
                and not isinstance(x, bool) and not isinstance(y, bool)
                and isinstance(x, int) and isinstance(y, int)):
            out = self._mouse("click", x, y)
            if isinstance(out, dict):
                out = dict(out, via="click_fallback", role=role, name=name)
            return out
        raise AdapterError("control_" + err[:40])

    def note_action_done(self) -> None:
        """Remember the OS input timestamp right after our own synthetic act.

        Synthetic key/mouse events can take a few dozen ms to be reflected in
        the OS input timestamp; wait briefly so the recorded marker is newer
        than our own action and cannot be mistaken for human takeover.
        """
        try:
            self._sleep(0.15)
        except Exception:  # noqa: BLE001
            pass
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

    def release_inputs(self) -> dict:
        try:
            out = self._release()
        except Exception:  # noqa: BLE001
            out = {"ok": False}
        return out if isinstance(out, dict) else {"ok": True}

    def cancel_injections(self) -> dict:
        self.generation += 1
        self.released += 1
        return self.release_inputs()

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
