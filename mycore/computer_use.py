"""mycore.computer_use — multi-step desktop plans with checked controls (desktop car).

A bounded batch of accessibility-tree steps (check / act / type / wait /
verify) that runs as ONE plan instead of one model round-trip per click.
Every step names a window + role + control NAME (never coordinates), is
checked against the live tree immediately before acting, and retries a slow
screen briefly instead of acting blind.

Trust boundary (fail-closed):
  * ships OFF (`computer_use.enabled = false`);
  * high-risk controls (delete/pay/buy/send/confirm/submit/transfer/uninstall/
    reset/shutdown/formatted texts) require an owner approval plan bound to
    the exact step list (fleetplan store); a batch without that approval is
    refused and files a pending plan instead of acting;
  * accessibility steps (check/verify/act/type on a named control) use
    Windows UIA / macOS Accessibility through mycore.eyes / macdesktop;
  * optional first-class input (`computer_use.input_enabled`, default OFF):
    screenshot, mouse move/click/scroll by coordinates, global keyboard
    type/key, and process list/kill through mycore.desktop_input; every
    pointer/keyboard/kill step is high-risk and ALWAYS needs a fresh owner
    approval plan (one use, digest-bound);
  * bounded steps/waits/text lengths; errors stop the batch with step index.

English comments per repo i18n policy (Chinese risk words as \\u escapes).
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

DEFAULTS = {"enabled": False, "approval": "high", "max_steps": 10,
            "max_wait_ms": 5000, "retry_ms": 250, "max_retries": 6,
            "input_enabled": False, "narrate_alerts": False,
            "backend": "builtin"}
BACKENDS = ("builtin", "deskdive")
MAX_STEPS_HARD = 20
MAX_TEXT = 500

_HIGH_RISK_RE = re.compile(
    r"(?i)\b(delete|remove|erase|pay|buy|sell|send|submit|confirm|transfer|"
    r"uninstall|format|reset|shutdown|restart|close|approve|withdraw)\b|"
    r"[\u5220\u9664\u652f\u4ed8\u8d2d\u4e70\u53d1\u9001\u786e\u8ba4\u8f6c"
    r"\u8d26\u5378\u8f7d\u683c\u5f0f\u5316\u91cd\u7f6e\u5173\u95ed\u6279"
    r"\u51c6\u63d0\u73b0]")
_SENSITIVE_VALUE_RE = re.compile(
    r"(?i)(password|passwd|secret|api[_-]?key|token|passphrase|pin)\s*[=:]?")


def settings_block(raw: object) -> tuple[dict, str]:
    if raw is None:
        return dict(DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULTS), "computer_use must be an object"
    out = dict(DEFAULTS)
    for key, val in raw.items():
        if key not in DEFAULTS:
            return out, f"unknown computer_use key: {key}"
        if key == "enabled":
            if not isinstance(val, bool):
                return out, "computer_use.enabled must be true|false"
            out[key] = val
        elif key == "approval":
            if val not in ("high", "all", "none"):
                return out, "computer_use.approval must be high|all|none"
            out[key] = val
        elif key == "input_enabled":
            if not isinstance(val, bool):
                return out, "computer_use.input_enabled must be true|false"
            out[key] = val
        elif key == "narrate_alerts":
            if not isinstance(val, bool):
                return out, "computer_use.narrate_alerts must be true|false"
            out[key] = val
        elif key == "backend":
            if val not in BACKENDS:
                return out, "computer_use.backend must be builtin|deskdive"
            out[key] = val
        else:
            lo, hi = (1, MAX_STEPS_HARD) if key == "max_steps" else (
                (0, 15000) if key == "max_wait_ms" else (
                    (25, 5000) if key == "retry_ms" else (0, 20)))
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not lo <= val <= hi:
                return out, f"computer_use.{key} must be an integer in {lo}..{hi}"
            out[key] = val
    return out, ""


def read_settings() -> dict:
    import json
    from lib import profile_paths as pp
    try:
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        clean, err = settings_block(doc.get("computer_use")
                                    if isinstance(doc, dict) else None)
        return clean if not err else dict(DEFAULTS)
    except Exception:  # noqa: BLE001
        return dict(DEFAULTS)


ASSIST_FILE = "assist.json"
ASSIST_TTL = 900.0


def _assist_path(state_dir=None) -> Path:
    from lib import profile_paths as pp
    base = Path(state_dir) if state_dir is not None else pp.state_dir(
        Path(__file__).resolve().parent.parent)
    return base / "computer" / ASSIST_FILE


def assist_mark(active: bool, *, state_dir=None, now: float | None = None) -> bool:
    """Transient "the dog is operating this computer" marker for the Desktop.

    Written only around a concrete desktop batch, removed in a finally; a stale
    marker expires after ASSIST_TTL so a crashed process cannot pin the UI in
    assist mode forever. Never a credential, never screen content.
    """
    try:
        path = _assist_path(state_dir)
        if active:
            stamp = float(time.time() if now is None else now)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"active": True, "since": stamp,
                                       "updated": stamp}), encoding="utf-8")
            tmp.replace(path)
        else:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
        return True
    except Exception:  # noqa: BLE001 — a marker must never break the action
        return False


def assist_status(*, state_dir=None, now: float | None = None) -> dict:
    """{"active": bool, "since": float} — honest, stale markers are inactive."""
    try:
        doc = json.loads(_assist_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"active": False}
    if not isinstance(doc, dict) or doc.get("active") is not True:
        return {"active": False}
    stamp = float(time.time() if now is None else now)
    try:
        updated = float(doc.get("updated") or 0.0)
        since = float(doc.get("since") or updated)
    except (TypeError, ValueError):
        return {"active": False}
    if stamp - updated > ASSIST_TTL:
        return {"active": False}
    return {"active": True, "since": since}


def platform_probe(probe_fn=None, runner=None) -> dict:
    """Honest capability report (platform/backend/available/why)."""
    try:
        if probe_fn is not None:
            p = probe_fn()
            if isinstance(p, dict):
                return p
        if sys.platform.lower().startswith("darwin"):
            from . import macdesktop
            return macdesktop.probe(runner=runner)
        from . import eyes
        return eyes.probe()
    except Exception as e:  # noqa: BLE001
        return {"platform": "unknown", "backend": "", "available": False,
                "why": f"capability probe unavailable ({type(e).__name__})"}


def is_high_risk(name: object, value: object = None) -> bool:
    label = str(name or "")
    if _HIGH_RISK_RE.search(label):
        return True
    if value is not None and _SENSITIVE_VALUE_RE.search(str(value)):
        return True
    return False


def normalise_steps(raw_steps: object, max_steps: int = 10) -> list[dict]:
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("steps must be a non-empty array")
    if len(raw_steps) > min(MAX_STEPS_HARD, max(1, int(max_steps))):
        raise ValueError(f"too many steps (max {min(MAX_STEPS_HARD, max_steps)})")
    out: list[dict] = []
    for i, raw in enumerate(raw_steps, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"step {i} must be an object")
        kind = str(raw.get("op") or raw.get("kind") or "").strip().lower()
        if kind in ("click", "activate"):
            kind = "act"
            verb = "activate"
        elif kind in ("setvalue", "set_value"):
            kind = "act"
            verb = "setvalue"
        elif kind == "act":
            verb = str(raw.get("verb") or "activate").lower()
        else:
            verb = ""
        step = {"n": i, "op": kind}
        if kind == "screenshot":
            step["high_risk"] = False
            out.append(step)
            continue
        if kind == "mouse":
            act = str(raw.get("action") or "click").strip().lower()
            if act not in ("move", "click", "double_click", "right_click",
                           "middle_click", "scroll"):
                raise ValueError(f"step {i}: mouse action must be move|click|"
                                 "double_click|right_click|middle_click|scroll")
            step["action"] = act
            x, y = raw.get("x"), raw.get("y")
            if x is not None or y is not None:
                if isinstance(x, bool) or isinstance(y, bool) \
                        or not isinstance(x, int) or not isinstance(y, int) \
                        or not 0 <= x <= 10000 or not 0 <= y <= 10000:
                    raise ValueError(f"step {i}: x and y must be integers 0..10000")
                step["x"], step["y"] = x, y
            elif act != "scroll":
                raise ValueError(f"step {i}: mouse {act} needs x and y")
            if act == "scroll":
                delta = raw.get("delta", 0)
                if isinstance(delta, bool) or not isinstance(delta, int) \
                        or not -1200 <= delta <= 1200:
                    raise ValueError(f"step {i}: delta must be an integer -1200..1200")
                step["delta"] = delta
            step["high_risk"] = True
            step["always_approve"] = True
            out.append(step)
            continue
        if kind in ("type_text", "typetext"):
            kind = "type_text"
            text = raw.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"step {i}: type needs non-empty text")
            if len(text) > 500:
                raise ValueError(f"step {i}: text must be <= 500 characters")
            step["text"] = text
            step["high_risk"] = True
            step["always_approve"] = True
            out.append(step)
            continue
        if kind == "key":
            combo = raw.get("combo")
            if not isinstance(combo, str) or not combo.strip():
                raise ValueError(f"step {i}: key needs combo like CTRL+S")
            from . import desktop_input as _di
            try:
                _di.parse_combo(combo)
            except Exception as e:  # noqa: BLE001
                raise ValueError(f"step {i}: {e}") from None
            step["combo"] = combo.strip()[:80]
            step["high_risk"] = True
            step["always_approve"] = True
            out.append(step)
            continue
        if kind == "process":
            act = str(raw.get("action") or "list").strip().lower()
            if act not in ("list", "kill"):
                raise ValueError(f"step {i}: process action must be list|kill")
            step["action"] = act
            if act == "kill":
                pid = raw.get("pid")
                if isinstance(pid, bool) or not isinstance(pid, int):
                    raise ValueError(f"step {i}: pid must be an integer")
                from . import desktop_input as _di
                try:
                    _di._check_pid(pid)
                except Exception as e:  # noqa: BLE001
                    raise ValueError(f"step {i}: {e}") from None
                step["pid"] = pid
                step["high_risk"] = True
                step["always_approve"] = True
            else:
                step["high_risk"] = False
                limit = raw.get("limit", 100)
                if isinstance(limit, bool) or not isinstance(limit, int) \
                        or not 1 <= limit <= 200:
                    raise ValueError(f"step {i}: limit must be 1..200")
                step["limit"] = limit
            out.append(step)
            continue
        if kind == "wait":
            ms = raw.get("ms", 250)
            if isinstance(ms, bool) or not isinstance(ms, (int, float)) \
                    or not 0 <= ms <= 15000:
                raise ValueError(f"step {i}: ms must be 0..15000")
            step["ms"] = int(ms)
        elif kind in ("check", "verify"):
            step["window"] = str(raw.get("window") or "").strip()[:120]
            step["role"] = str(raw.get("role") or "").strip()[:40]
            step["name"] = str(raw.get("name") or "").strip()[:80]
            if not step["window"]:
                raise ValueError(f"step {i}: window is required")
            if step.get("expect"):
                step["expect"] = str(raw.get("expect"))[:80]
        elif kind == "act":
            step["window"] = str(raw.get("window") or "").strip()[:120]
            step["role"] = str(raw.get("role") or "").strip()[:40]
            step["name"] = str(raw.get("name") or "").strip()[:80]
            if not step["window"] or not step["role"] or not step["name"]:
                raise ValueError(f"step {i}: window, role and name are required")
            if verb not in ("activate", "setvalue"):
                raise ValueError(f"step {i}: verb must be activate|setvalue")
            step["verb"] = verb
            if verb == "setvalue":
                val = raw.get("value", raw.get("text", ""))
                if not isinstance(val, str) or len(val) > MAX_TEXT:
                    raise ValueError(f"step {i}: value must be a string <= {MAX_TEXT} chars")
                step["value"] = val
            step["high_risk"] = is_high_risk(step["name"], step.get("value"))
        else:
            raise ValueError(f"step {i}: op must be check|act|type|wait|verify")
        out.append(step)
    return out


def plan_batch(raw_steps: object, cfg: dict | None = None,
               probe_fn=None, runner=None) -> dict:
    cfg = cfg or read_settings()
    try:
        steps = normalise_steps(raw_steps, int(cfg.get("max_steps") or 10))
    except ValueError as e:
        return {"ok": False, "error": str(e), "steps": []}
    input_ops = {"screenshot", "mouse", "type_text", "key", "process"}
    uses_input = any(s.get("op") in input_ops for s in steps)
    if uses_input and not cfg.get("input_enabled"):
        return {"ok": False, "error": "desktop input is off — enable "
                "computer_use.input_enabled first", "steps": []}
    high = [s["n"] for s in steps if s.get("high_risk")]
    always = any(s.get("always_approve") for s in steps)
    needs = bool(high) and (cfg.get("approval") != "none" or always)
    if cfg.get("approval") == "all":
        needs = True
    return {"ok": True, "enabled": bool(cfg.get("enabled")), "steps": steps,
            "high_risk_steps": high, "needs_approval": needs,
            "backend": platform_probe(probe_fn, runner)}


def preview_of(steps: list[dict]) -> dict:
    """Exact digest-bound approval preview for a desktop batch."""
    return {"kind": "computer-use", "steps": steps,
            "scope": {"cwd": ".", "roots": [], "state": ""},
            "tasks": [{"brief": "execute desktop batch",
                       "tools": ["run_bash"]}]}


def _default_plan_fn(step: dict) -> dict:
    if sys.platform.lower().startswith("darwin"):
        from . import macdesktop
        return macdesktop.plan(window=step["window"], role=step["role"],
                               name=step["name"], verb=step["verb"],
                               value=step.get("value"))
    from . import eyes
    return eyes.plan(window=step["window"], role=step["role"],
                     name=step["name"], verb=step["verb"],
                     value=step.get("value"))


def _default_act_fn(step: dict) -> dict:
    if sys.platform.lower().startswith("darwin"):
        from . import macdesktop
        return macdesktop.act(window=step["window"], role=step["role"],
                              name=step["name"], verb=step["verb"],
                              value=step.get("value"), yes=True)
    from . import eyes
    return eyes.act(window=step["window"], role=step["role"],
                    name=step["name"], verb=step["verb"],
                    value=step.get("value"), yes=True)


def _default_look_fn(step: dict) -> dict:
    if sys.platform.lower().startswith("darwin"):
        from . import macdesktop
        return macdesktop.look(window=step.get("window") or "", limit=80)
    from . import eyes
    return eyes.look(limit=80, window=step.get("window") or None)


def _default_input_fn(step: dict) -> dict:
    from . import desktop_input as di
    op = step["op"]
    if op == "screenshot":
        return di.screenshot()
    if op == "mouse":
        return di.mouse(step.get("action"), step.get("x"), step.get("y"),
                        delta=int(step.get("delta") or 0))
    if op == "type_text":
        return di.keyboard("type", text=step.get("text"))
    if op == "key":
        return di.keyboard("key", combo=step.get("combo"))
    if op == "process":
        return di.processes(step.get("action"),
                            pid=step.get("pid"), limit=int(step.get("limit") or 100))
    raise ValueError("unknown input op")


def execute_batch(raw_steps: object, *, approval: str = "",
                  cfg: dict | None = None, plan_fn=None, act_fn=None,
                  look_fn=None, sleep_fn=None, probe_fn=None,
                  runner=None, input_fn=None, marker_fn=None,
                  release_fn=None) -> dict:
    """Run one bounded batch. Never raises; returns per-step results.

    Approval: when `needs_approval`, an owner-approved fleetplan id must be
    passed and its preview must match these exact steps; it is consumed once.

    Physical takeover (v0.5.232): between automated steps and during `wait`
    the last-input marker is compared against the marker taken after our own
    synthetic input. A newer marker means a human moved the mouse/pressed a
    key — the batch pauses immediately with error `physical_takeover`, releases
    held modifiers/buttons, and stops. On platforms without a marker the check
    is a no-op (honest absence, never a fake claim).
    """
    cfg = cfg or read_settings()
    sleep_fn = sleep_fn or time.sleep
    plan_fn = plan_fn or _default_plan_fn
    act_fn = act_fn or _default_act_fn
    look_fn = look_fn or _default_look_fn
    if not cfg.get("enabled"):
        return {"ok": False, "error": "computer_use_disabled", "steps": [],
                "executed": 0}
    plan = plan_batch(raw_steps, cfg, probe_fn=probe_fn, runner=runner)
    if not plan.get("ok"):
        return {"ok": False, "error": plan.get("error"), "steps": [],
                "executed": 0}
    steps = plan["steps"]
    probe = (platform_probe(probe_fn, runner) if probe_fn is not None
             or sys.platform.lower().startswith("darwin")
             else (plan.get("backend") or platform_probe()))
    available = bool(probe.get("available")) or runner is not None
    if not available:
        return {"ok": False, "error": "platform_unavailable",
                "why": str(probe.get("why") or "no desktop backend"), "steps": [],
                "executed": 0}
    if plan["needs_approval"]:
        if not approval:
            from . import fleetplan
            prev = preview_of(steps)
            filed = fleetplan.propose(prev)
            return {"ok": False, "error": "approval_required",
                    "plan_id": filed.get("id"), "detail": filed.get("error", ""),
                    "high_risk_steps": plan["high_risk_steps"],
                    "steps": [], "executed": 0}
        from . import fleetplan
        if not fleetplan.consume(str(approval), preview_of(steps)):
            return {"ok": False, "error": "approval_invalid", "steps": [],
                    "executed": 0}
    results: list[dict] = []
    executed = 0
    # Physical takeover monitor (real OS input marker). Defaults to the
    # local desktop_input reader; tests inject marker_fn/release_fn.
    if marker_fn is None or release_fn is None:
        try:
            from . import desktop_input as _di
            if marker_fn is None:
                marker_fn = _di.input_marker
            if release_fn is None:
                release_fn = _di.release_inputs
        except Exception:  # noqa: BLE001
            pass

    def _marker() -> float | None:
        if marker_fn is None:
            return None
        try:
            val = marker_fn()
        except Exception:  # noqa: BLE001
            return None
        return float(val) if isinstance(val, (int, float)) else None

    def _human_took_over(baseline: float | None) -> bool:
        if baseline is None:
            return False
        current = _marker()
        if current is None:
            return False
        # 150 ms tolerance absorbs clock rounding between reads
        return current > baseline + 0.15

    def _release() -> None:
        if release_fn is None:
            return
        try:
            release_fn()
        except Exception:  # noqa: BLE001
            pass

    def _takeover(step: dict, results_now: list, executed_now: int) -> dict:
        _release()
        rec = {"n": step.get("n"), "op": step.get("op") or "",
               "ok": False, "error": "physical_takeover"}
        results_now.append(rec)
        return {"ok": False, "error": "physical_takeover",
                "reason": "human input detected — automation paused and held "
                          "inputs were released",
                "failed_step": step.get("n"), "steps": results_now,
                "executed": executed_now}

    last_marker = _marker()
    for step in steps:
        op = step["op"]
        rec = {"n": step["n"], "op": op}
        try:
            if _human_took_over(last_marker):
                return _takeover(step, results, executed)
            if op in ("screenshot", "mouse", "type_text", "key", "process"):
                if not cfg.get("input_enabled"):
                    rec.update({"ok": False, "error": "input_disabled"})
                    results.append(rec)
                    return {"ok": False, "error": "input_disabled",
                            "failed_step": step["n"], "steps": results,
                            "executed": executed}
                fn = input_fn or _default_input_fn
                out_in = fn(step)
                ok_in = bool((out_in or {}).get("ok")) if isinstance(out_in, dict) else False
                if ok_in and op in ("screenshot", "mouse", "type_text", "key",
                                    "process"):
                    if "done" in (out_in or {}):
                        ok_in = bool(out_in.get("done", True))
                rec["ok"] = ok_in
                if isinstance(out_in, dict):
                    for k in ("path", "bytes", "width", "height", "action",
                              "pid", "count", "processes"):
                        if k in out_in:
                            rec[k] = out_in[k]
                if not ok_in:
                    rec["error"] = str((out_in or {}).get("error") or "input_failed") \
                        if isinstance(out_in, dict) else "input_failed"
                if ok_in:
                    executed += 1
                    if op in ("mouse", "type_text", "key"):
                        # our own injected input moved the marker: re-baseline
                        # so only NEW human input counts as takeover
                        last_marker = _marker()
                results.append(rec)
                if not ok_in:
                    return {"ok": False, "error": rec["error"],
                            "failed_step": step["n"], "steps": results,
                            "executed": executed}
                continue
            if op == "wait":
                total_ms = min(step["ms"], int(cfg.get("max_wait_ms") or 5000))
                if marker_fn is None or last_marker is None:
                    sleep_fn(total_ms / 1000.0)
                else:
                    remaining = float(total_ms)
                    while remaining > 0:
                        chunk = min(50.0, remaining)
                        sleep_fn(chunk / 1000.0)
                        remaining -= chunk
                        if _human_took_over(last_marker):
                            return _takeover(step, results, executed)
                rec["ok"] = True
            elif op in ("check", "verify"):
                found = False
                last_err = ""
                for attempt in range(max(1, int(cfg.get("max_retries") or 6))):
                    try:
                        looked = look_fn(step)
                        found = _look_has(looked, step)
                        if found:
                            break
                        last_err = "control_not_found"
                    except Exception as e:  # noqa: BLE001
                        last_err = type(e).__name__
                    sleep_fn(max(0.0, int(cfg.get("retry_ms") or 250) / 1000.0))
                rec.update({"ok": found, "found": found,
                            "error": "" if found else last_err})
                if not found:
                    results.append(rec)
                    return {"ok": False, "error": last_err or "check_failed",
                            "failed_step": step["n"], "steps": results,
                            "executed": executed}
            elif op == "act":
                resolved = None
                last_err = ""
                for attempt in range(max(1, int(cfg.get("max_retries") or 6))):
                    try:
                        p = plan_fn(step)
                        if isinstance(p, dict) and p.get("ok", True) and \
                                not p.get("error"):
                            resolved = p
                            break
                        last_err = str((p or {}).get("error") or "control_not_found")
                    except Exception as e:  # noqa: BLE001
                        last_err = type(e).__name__
                    sleep_fn(max(0.0, int(cfg.get("retry_ms") or 250) / 1000.0))
                if resolved is None:
                    rec.update({"ok": False, "error": last_err or "control_not_found"})
                    results.append(rec)
                    return {"ok": False, "error": last_err or "control_not_found",
                            "failed_step": step["n"], "steps": results,
                            "executed": executed}
                out = act_fn(step)
                ok = bool((out or {}).get("ok")) and bool((out or {}).get("done"))
                rec.update({"ok": ok, "error": "" if ok else "act_failed"})
                if ok:
                    executed += 1
                    last_marker = _marker()
                sleep_fn(max(0.0, int(cfg.get("retry_ms") or 250) / 1000.0))
                results.append(rec)
                if not ok:
                    return {"ok": False, "error": "act_failed",
                            "failed_step": step["n"], "steps": results,
                            "executed": executed}
                continue
        except Exception as e:  # noqa: BLE001
            # InputError carries user-actionable refusals (permission,
            # missing OCR engine, bad coordinates); keep its sentence instead
            # of a bare class name so the console can explain the fix.
            msg = str(e).strip()[:240] if type(e).__name__ == "InputError" else ""
            msg = msg or type(e).__name__
            rec.update({"ok": False, "error": msg})
            results.append(rec)
            return {"ok": False, "error": msg,
                    "failed_step": step["n"], "steps": results,
                    "executed": executed}
        results.append(rec)
    return {"ok": True, "error": "", "steps": results, "executed": executed}


def _look_has(looked: object, step: dict) -> bool:
    """Check that a look result contains the target window/control."""
    if not isinstance(looked, dict):
        return False
    window = str(step.get("window") or "").lower()
    title = str(looked.get("window") or "").lower()
    if window and title and window not in title and title not in window:
        return False
    rows = looked.get("rows") or looked.get("elements") or []
    role = str(step.get("role") or "").lower()
    name = str(step.get("name") or "").lower()
    expect = str(step.get("expect") or "").lower()
    for row in rows:
        if not isinstance(row, dict):
            continue
        r_role = str(row.get("role") or "").lower()
        r_name = str(row.get("name") or "").lower()
        if role and r_role != role and role not in r_role:
            continue
        if name and name not in r_name:
            continue
        if expect and expect not in r_name and expect not in str(row).lower():
            continue
        return True
    if not name and not expect:
        return True
    return False
