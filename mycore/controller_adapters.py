"""Unified built-in controller adapters (SSOT Phase C E-DUAL-3).

Maps Computer/Browser/Terminal/Camera behind the one local controller
interface: capability/health discovery, optional injected runners, evidence
gating and honest fallback when a backend is unavailable. No network or device
interaction happens at import/health time unless a caller invokes an action.
"""
from __future__ import annotations

import shutil
import sys

KINDS = ("computer", "browser", "terminal", "camera")


def _result(ok: bool, evidence: str = "", error: str = "") -> dict:
    out = {"ok": bool(ok)}
    if evidence:
        out["evidence"] = str(evidence)[:400]
    if error:
        out["error"] = str(error)[:120]
    return out


def computer_status() -> dict:
    try:
        from mycore import desktop_input as di
        cap = di.capability()
        return _result(bool(cap.get("available")),
                       "computer " + str(cap.get("platform")) + " " +
                       str(cap.get("backend")) + " available=" +
                       str(bool(cap.get("available"))),
                       "" if cap.get("available") else str(cap.get("why") or ""))
    except Exception as exc:  # noqa: BLE001
        return _result(False, error=type(exc).__name__)


def browser_status() -> dict:
    try:
        from mycore import browser as br
        ok = bool(br.available())
        return _result(ok, "browser available=" + str(ok),
                       "" if ok else "browser executable not found")
    except Exception as exc:  # noqa: BLE001
        return _result(False, error=type(exc).__name__)


def terminal_status() -> dict:
    shell = shutil.which("bash") or shutil.which("sh") or shutil.which("cmd.exe")
    return _result(bool(shell), "terminal shell=" + str(shell or "none"),
                   "" if shell else "no local shell found")


def camera_status() -> dict:
    return _result(False, "", "camera requires the local camera page and owner permission")


def health(overrides: dict | None = None) -> dict:
    checks = {"computer": computer_status, "browser": browser_status,
              "terminal": terminal_status, "camera": camera_status}
    ov = overrides if isinstance(overrides, dict) else {}
    rows = []
    for kind in KINDS:
        fn = ov.get(kind) or checks[kind]
        try:
            res = fn() if callable(fn) else fn
        except Exception as exc:  # noqa: BLE001
            res = _result(False, error=type(exc).__name__)
        if not isinstance(res, dict):
            res = _result(False, error="bad_health_result")
        rows.append({"kind": kind, "available": bool(res.get("ok")),
                     "evidence": str(res.get("evidence") or ""),
                     "why": str(res.get("error") or "")})
    return {"ok": True, "controllers": rows,
            "available": [r["kind"] for r in rows if r["available"]]}


def select_available(health_doc: dict | None = None) -> list[str]:
    doc = health_doc if isinstance(health_doc, dict) else health()
    return [r["kind"] for r in doc.get("controllers") or []
            if isinstance(r, dict) and r.get("available") is True]


def make_computer_handler(adapter=None):
    """Build the computer handler; an adapter can be injected for tests/fakes."""
    def handler(action: str, params: dict, ctx: dict) -> dict:
        if action == "status":
            return computer_status()
        if adapter is None:
            return _result(False, error="no_adapter")
        if action == "observe":
            try:
                obs = adapter.observe()
                if not isinstance(obs, dict) or not obs:
                    return _result(False, error="empty_observation")
                ev = "window=" + str(obs.get("window") or "")[:80] + \
                     " digest=" + str(obs.get("screenshot_digest") or "")[:32]
                return _result(True, ev)
            except Exception as exc:  # noqa: BLE001
                return _result(False, error=type(exc).__name__)
        if action in ("act", "click", "type", "key", "drag", "scroll",
                      "double_click", "right_click", "middle_click"):
            try:
                payload = dict(params or {})
                payload.setdefault("kind", action if action != "act"
                                   else str(payload.get("kind") or "click"))
                res = adapter.act(payload)
                ok = isinstance(res, dict) and res.get("ok", True) is not False
                return _result(ok, "action=" + str(payload.get("kind")),
                               "" if ok else str((res or {}).get("error") or "failed"))
            except Exception as exc:  # noqa: BLE001
                return _result(False, error=type(exc).__name__)
        return _result(False, error="unsupported_action")
    return handler


def make_browser_handler(runner=None):
    def handler(action: str, params: dict, ctx: dict) -> dict:
        if action == "status":
            return browser_status()
        if not callable(runner):
            return _result(False, error="no_browser_runner")
        try:
            res = runner(action, dict(params or {}), dict(ctx or {}))
            if isinstance(res, dict):
                return _result(bool(res.get("ok")), str(res.get("evidence") or ""),
                               str(res.get("error") or ""))
            return _result(bool(res), str(res or ""))
        except Exception as exc:  # noqa: BLE001
            return _result(False, error=type(exc).__name__)
    return handler


def make_terminal_handler(runner=None):
    def handler(action: str, params: dict, ctx: dict) -> dict:
        if action == "status":
            return terminal_status()
        if not callable(runner):
            return _result(False, error="no_terminal_runner")
        try:
            res = runner(action, dict(params or {}), dict(ctx or {}))
            if isinstance(res, dict):
                return _result(bool(res.get("ok")), str(res.get("evidence") or ""),
                               str(res.get("error") or ""))
            return _result(bool(res), str(res or ""))
        except Exception as exc:  # noqa: BLE001
            return _result(False, error=type(exc).__name__)
    return handler


def make_camera_handler(runner=None):
    def handler(action: str, params: dict, ctx: dict) -> dict:
        if action == "status":
            return camera_status()
        if not callable(runner):
            return _result(False, error="no_camera_runner")
        try:
            res = runner(action, dict(params or {}), dict(ctx or {}))
            if isinstance(res, dict):
                return _result(bool(res.get("ok")), str(res.get("evidence") or ""),
                               str(res.get("error") or ""))
            return _result(bool(res), str(res or ""))
        except Exception as exc:  # noqa: BLE001
            return _result(False, error=type(exc).__name__)
    return handler


def build_handlers(*, adapter=None, browser_runner=None, terminal_runner=None,
                   camera_runner=None) -> dict:
    return {"computer": make_computer_handler(adapter),
            "browser": make_browser_handler(browser_runner),
            "terminal": make_terminal_handler(terminal_runner),
            "camera": make_camera_handler(camera_runner)}
