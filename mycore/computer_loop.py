"""Desktop takeover runtime (SSOT Phase C, E-SKY-1/2/4/8).

A deterministic observe -> plan -> act -> verify loop with:
  * observation-bound actions: every action carries the observation id/epoch
    it was planned from; a changed window/epoch refuses the action;
  * human-first yield: user activity cancels injections immediately, pauses
    the job, and resume re-observes without repeating completed steps;
  * sensitive-surface block: password managers, banking/payment and system
    security windows are refused before any input injection;
  * journal before dispatch: in-flight actions are persisted first; an
    exception/timeout marks them uncertain (never silently retried);
  * evidence-gated completion: done without verifier proof is unverified,
    not success; cancellation/steering keeps completed-step history;
  * focus restoration and an audit tail with no raw typed text.

All side effects go through an injected adapter (desktop_input / Eyes /
DeskDive / tests) so this module stays pure and portable. English source.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

SENSITIVE_WORDS = (
    "keepass", "1password", "bitwarden", "lastpass", "password manager",
    "keychain", "credential manager", "bank", "banking", "paypal", "alipay",
    "payment", "checkout", "wallet seed", "metamask", "system settings",
    "security & privacy", "windows security", "user account control", "uac",
    "\u5bc6\u7801\u7ba1\u7406\u5668", "\u94f6\u884c", "\u652f\u4ed8",
    "\u652f\u4ed8\u5b9d", "\u5fae\u4fe1\u652f\u4ed8", "\u94a5\u5319\u4e32",
    "\u7cfb\u7edf\u5b89\u5168",
)
BLOCKED_ACTION_KINDS = ("seed", "private_key", "export_password")
ACTION_KINDS = ("click", "double_click", "right_click", "key", "text",
                "scroll", "drag", "focus_app", "launch_app", "wait", "clipboard")
DEFAULT_MAX_STEPS = 20
JOURNAL_FILE = "job.json"


class LoopError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def action_digest(action: dict) -> str:
    """Stable digest of an action; typed text is hashed, never stored raw."""
    clean = {}
    for k in sorted(action):
        if k in ("observation_id", "epoch"):
            continue
        v = action[k]
        if k == "text":
            v = {"chars": len(str(v)), "sha256": hashlib.sha256(
                str(v).encode("utf-8")).hexdigest()[:16]}
        clean[k] = v
    raw = json.dumps(clean, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=True, default=str)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def sensitive_surface(observation: dict | None) -> str:
    """Return a matched sensitive word (or "") for window/title/app names."""
    if not isinstance(observation, dict):
        return ""
    parts = [observation.get(k) for k in ("window", "title", "app", "name")]
    hay = " ".join(str(p or "") for p in parts).lower()
    for word in SENSITIVE_WORDS:
        if word in hay:
            return word
    return ""


class TakeoverJob:
    """One observe/plan/act/verify job with yield/resume and evidence."""

    def __init__(self, goal: str, *, state_dir=None, max_steps: int = DEFAULT_MAX_STEPS,
                 now=None, restore_focus: bool = True, step_delay_ms: int = 0,
                 mode: str = "drive"):
        self.goal = str(goal or "").strip()[:500]
        self.mode = str(mode or "drive").strip().lower()
        if self.mode not in ("drive", "dry_run", "guide", "background"):
            raise LoopError("bad_mode")
        self.state_dir = Path(state_dir) if state_dir else None
        self.max_steps = max(1, min(int(max_steps or DEFAULT_MAX_STEPS), 100))
        self._now = now or time.time
        self.steps: list[dict] = []
        self.evidence: list[dict] = []
        self.audit: list[dict] = []
        self.status = "idle"
        self.paused = False
        self.pause_reason = ""
        self.steer_text = ""
        self.epoch = 0
        self.observation: dict | None = None
        self.previous_window = ""
        self.current: dict | None = None
        self.completed: list[str] = []
        self.yield_count = 0
        self._cancel_injections = None
        self._started_at = None
        self.restore_focus = restore_focus is not False
        try:
            self.step_delay_ms = max(0, min(int(step_delay_ms or 0), 2000))
        except (TypeError, ValueError):
            self.step_delay_ms = 0

    # ------------------------------------------------------------ journal --
    def _path(self) -> Path | None:
        if self.state_dir is None:
            return None
        return self.state_dir / "computer" / JOURNAL_FILE

    def save(self) -> None:
        path = self._path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        doc = {"goal": self.goal, "status": self.status, "paused": self.paused,
               "steer": self.steer_text[:200], "steps": self.steps[-200:],
               "evidence": self.evidence[-100:], "completed": self.completed[-200:],
               "epoch": self.epoch, "updated": float(self._now())}
        tmp = path.with_suffix(".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        finally:
            os.close(fd)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)

    def _note(self, event: str, **fields) -> None:
        row = {"at": round(float(self._now()), 3), "event": event}
        for k, v in fields.items():
            if isinstance(v, (str, int, float, bool)) or v is None:
                row[k] = (str(v)[:120] if isinstance(v, str) else v)
        self.audit = (self.audit + [row])[-200:]

    # ------------------------------------------------------------ control --
    def notify_user_activity(self, kind: str = "input", adapter=None) -> dict:
        """User touched the machine: stop injections now, yield, remember."""
        started = float(self._now())
        self.paused = True
        self.pause_reason = str(kind or "input")[:40]
        self.yield_count += 1
        if self.current and self.current.get("status") == "in_flight":
            self.current["status"] = "interrupted"
            self.current["uncertain"] = True
        try:
            fn = getattr(adapter, "cancel_injections", None) if adapter else self._cancel_injections
            if callable(fn):
                fn()
        except Exception:  # noqa: BLE001 — cancellation never crashes the yield path
            pass
        if self.status in ("running", "listening"):
            self.status = "paused"
        latency = max(0.0, (float(self._now()) - started) * 1000.0)
        self._note("yield", kind=self.pause_reason, latency_ms=round(latency, 1))
        self.save()
        return {"ok": True, "paused": True, "latency_ms": round(latency, 1)}

    def steer(self, text: str) -> dict:
        """User changed the goal mid-job: keep history, pass new goal next."""
        self.steer_text = str(text or "").strip()[:500]
        if self.current and self.current.get("status") == "in_flight":
            self.current["status"] = "cancelled"
            self.current["uncertain"] = True
        self._note("steer", chars=len(self.steer_text))
        self.save()
        return {"ok": True, "steer": self.steer_text}

    def resume(self) -> dict:
        if self.status in ("done", "cancelled"):
            return {"ok": False, "error": "job_finished"}
        self.paused = False
        self.pause_reason = ""
        self.status = "running"
        self._note("resume")
        self.save()
        return {"ok": True, "status": self.status}

    def cancel(self, reason: str = "user") -> dict:
        self.paused = False
        self.status = "cancelled"
        if self.current and self.current.get("status") == "in_flight":
            self.current["status"] = "cancelled"
            self.current["uncertain"] = True
        self._note("cancel", reason=str(reason)[:40])
        self.save()
        return {"ok": True, "status": self.status}

    # --------------------------------------------------------------- run --
    def _human_took_over(self, adapter) -> bool:
        """Compare current input marker with the marker right after our last
        synthetic action; newer means a person touched the machine."""
        marker = getattr(adapter, "self_marker", None)
        if marker is None:
            return False
        fn = getattr(adapter, "human_input_since", None)
        if not callable(fn):
            return False
        try:
            return bool(fn(marker))
        except Exception:  # noqa: BLE001
            return False

    def _observe(self, adapter) -> dict:
        obs = adapter.observe()
        if not isinstance(obs, dict):
            raise LoopError("bad_observation")
        self.epoch += 1
        obs = dict(obs)
        obs["epoch"] = self.epoch
        obs["id"] = hashlib.sha256(
            f"{self.epoch}:{obs.get('window','')}:{obs.get('title','')}:"
            f"{obs.get('screenshot_digest','')}".encode("utf-8")).hexdigest()[:16]
        self.observation = obs
        return obs

    def run(self, adapter, plan_next, *, verify_action=None, verify_task=None,
            max_retries: int = 1, approve_fn=None,
            early_assess: bool = False, preview_fn=None) -> dict:
        """Drive the loop until done/paused/cancelled/failed/unverified."""
        if not callable(plan_next):
            raise LoopError("bad_planner")
        try:
            if self._cancel_injections is None:
                self._cancel_injections = getattr(adapter, "cancel_injections", None)
        except Exception:  # noqa: BLE001
            self._cancel_injections = None
        if self.status in ("idle", "paused"):
            self.status = "running"
        self._started_at = float(self._now())
        first = None
        try:
            first = adapter.observe()
            if isinstance(first, dict):
                self.previous_window = str(first.get("app")
                                           or first.get("window") or "")
        except Exception:  # noqa: BLE001
            pass
        self._note("start", goal_chars=len(self.goal))
        self.save()
        budget = max(1, self.max_steps)
        used = 0
        while used < budget:
            if self.status == "cancelled":
                break
            if self.paused:
                self._finish_focus(adapter, "paused")
                return self._result("paused")
            _o0 = float(self._now())
            try:
                obs = self._observe(adapter)
            except Exception:  # noqa: BLE001
                self.status = "failed"
                self._note("observe_failed")
                self.save()
                self._finish_focus(adapter, "failed")
                return self._result("failed")
            obs_ms = round(max(0.0, (float(self._now()) - _o0) * 1000.0), 1)
            bad = sensitive_surface(obs)
            if bad:
                self.status = "blocked"
                self._note("blocked_sensitive", match=bad)
                self.save()
                self._finish_focus(adapter, "blocked")
                return self._result("blocked")
            if self._human_took_over(adapter):
                self.notify_user_activity("user", adapter)
                self._finish_focus(adapter, "paused")
                return self._result("paused")
            goal = self.steer_text or self.goal
            _p0 = float(self._now())
            try:
                nxt = plan_next(goal, obs, list(self.completed), list(self.steps))
            except Exception:  # noqa: BLE001
                self.status = "failed"
                self._note("plan_failed")
                self.save()
                self._finish_focus(adapter, "failed")
                return self._result("failed")
            plan_ms = round(max(0.0, (float(self._now()) - _p0) * 1000.0), 1)
            if nxt is None or (isinstance(nxt, dict) and nxt.get("done") is True):
                return self._finish(adapter, verify_task)
            if not isinstance(nxt, dict):
                self.status = "failed"
                self._note("plan_invalid")
                self.save()
                self._finish_focus(adapter, "failed")
                return self._result("failed")
            if self._human_took_over(adapter):
                self.notify_user_activity("user", adapter)
                self._finish_focus(adapter, "paused")
                return self._result("paused")
            if self.paused:
                self._finish_focus(adapter, "paused")
                return self._result("paused")
            action = dict(nxt)
            step_usage = action.pop("_usage", None)
            if not isinstance(step_usage, dict):
                step_usage = None
            kind = str(action.get("kind") or action.get("type") or "click")
            if kind in BLOCKED_ACTION_KINDS:
                self.status = "blocked"
                self._note("blocked_action", kind=kind)
                self.save()
                self._finish_focus(adapter, "blocked")
                return self._result("blocked")
            action.pop("done", None)
            action["observation_id"] = obs["id"]
            action["epoch"] = obs["epoch"]
            aid = str(action.get("id") or f"s{len(self.steps) + 1}")
            action["id"] = aid
            if aid in self.completed:
                self.status = "failed"
                self._note("duplicate_step", step=aid)
                self.save()
                return self._result("failed")
            from mycore import safety_gate as _sg
            try:
                verdict = _sg.evaluate_action(action, obs)
            except Exception:  # noqa: BLE001 — fail closed
                verdict = {"allow": False, "reason": "safety_gate_error"}
            if self.mode in ("dry_run", "guide"):
                params = {k: action[k] for k in
                          ("x", "y", "x2", "y2", "delta", "ms", "app", "combo",
                           "role")
                          if k in action and isinstance(
                              action[k], (int, float, str))}
                if "text" in action:
                    params["text_len"] = len(str(action.get("text") or ""))
                if "value" in action:
                    params["value_len"] = len(str(action.get("value") or ""))
                row = {"id": aid, "kind": kind, "observation_id": obs["id"],
                       "epoch": obs["epoch"], "params": params,
                       "status": "planned", "at": round(float(self._now()), 3),
                       "obs_ms": obs_ms, "plan_ms": plan_ms,
                       "uncertain": False}
                if step_usage is not None:
                    row["usage"] = step_usage
                if not verdict.get("allow"):
                    if verdict.get("requires_approval"):
                        row["needs_approval"] = True
                    else:
                        row["blocked_reason"] = str(verdict.get("reason") or "")
                self.steps.append(row)
                self._note("planned", step=aid, kind=kind,
                           needs_approval=bool(row.get("needs_approval")))
                if callable(preview_fn):
                    try:
                        preview_fn(action, obs)
                    except Exception:  # noqa: BLE001 — preview is best effort
                        pass
                self.status = "dry_run" if self.mode == "dry_run" else "guide"
                self.save()
                return self._result(self.status)
            if (not verdict.get("allow") and verdict.get("requires_approval")
                    and callable(approve_fn)):
                approved = False
                try:
                    approved = bool(approve_fn(action, obs))
                except Exception:  # noqa: BLE001
                    approved = False
                if approved:
                    verdict = _sg.evaluate_action(action, obs, approved=True)
                else:
                    self.paused = True
                    self.pause_reason = "approval"
                    self.status = "paused"
                    self._note("approval_required", reason=str(verdict.get("reason") or ""))
                    self.save()
                    self._finish_focus(adapter, "paused")
                    return self._result("paused")
            if not verdict.get("allow"):
                self.status = "blocked"
                self._note("blocked_safety", reason=str(verdict.get("reason") or ""))
                self.save()
                self._finish_focus(adapter, "blocked")
                return self._result("blocked")
            if self.mode == "background" and kind not in (
                    "activate", "setvalue", "wait", "screenshot"):
                self.status = "blocked"
                self._note("blocked_mode", reason="background_requires_control_action")
                self.save()
                self._finish_focus(adapter, "blocked")
                return self._result("blocked")
            dig = action_digest(action)
            params = {k: action[k] for k in
                      ("x", "y", "x2", "y2", "delta", "ms", "app", "combo")
                      if k in action and isinstance(
                          action[k], (int, float, str))}
            if "text" in action:
                params["text_len"] = len(str(action.get("text") or ""))
            row = {"id": aid, "kind": kind, "digest": dig[:16],
                   "observation_id": obs["id"], "epoch": obs["epoch"],
                   "params": params,
                   "status": "in_flight", "at": round(float(self._now()), 3),
                   "obs_ms": obs_ms, "plan_ms": plan_ms,
                   "uncertain": False}
            if step_usage is not None:
                row["usage"] = step_usage
            self.current = row
            self.steps.append(row)
            self._note("dispatch", step=aid, kind=kind, digest=dig[:12])
            self.save()                       # journal BEFORE dispatch
            attempts = 0
            done = False
            result = None
            while attempts <= max(0, int(max_retries)) and not done:
                attempts += 1
                started = float(self._now())
                try:
                    result = adapter.act(action)
                except Exception as e:  # noqa: BLE001
                    row["status"] = "uncertain"
                    row["uncertain"] = True
                    row["error"] = type(e).__name__
                    self._note("action_error", step=aid, error=type(e).__name__)
                    self.save()
                    # timeout/exception is uncertain: never auto-retry
                    self.status = "failed"
                    self._finish_focus(adapter, "failed")
                    return self._result("failed")
                if isinstance(result, dict) and result.get("yielded"):
                    row["status"] = "interrupted"
                    row["uncertain"] = True
                    self.paused = True
                    self.pause_reason = str(result.get("reason") or "user")
                    self.save()
                    self._finish_focus(adapter, "paused")
                    return self._result("paused")
                if self.paused or row.get("status") == "interrupted":
                    row["status"] = "interrupted"
                    row["uncertain"] = True
                    self.paused = True
                    self.pause_reason = self.pause_reason or "user"
                    self.save()
                    self._finish_focus(adapter, "paused")
                    return self._result("paused")
                note_done = getattr(adapter, "note_action_done", None)
                if callable(note_done):
                    try: note_done()
                    except Exception: pass
                ok = True
                if callable(verify_action):
                    try:
                        ok = bool(verify_action(action, obs, result))
                    except Exception:  # noqa: BLE001
                        ok = False
                if ok:
                    done = True
                else:
                    row["status"] = "verify_failed"
                    row["attempts"] = attempts
                    self._note("verify_failed", step=aid, attempt=attempts)
                row["ms"] = round(max(0.0, (float(self._now()) - started) * 1000.0), 1)
            if not done:
                self.status = "failed"
                row["status"] = "failed"
                self.save()
                self._finish_focus(adapter, "failed")
                return self._result("failed")
            row["status"] = "done"
            row["attempts"] = attempts
            self.completed.append(aid)
            self.evidence.append({
                "step": aid, "kind": kind, "digest": dig[:16],
                "observation_id": obs["id"], "epoch": obs["epoch"],
                "result_digest": hashlib.sha256(json.dumps(
                    result, sort_keys=True, ensure_ascii=True,
                    default=str).encode("ascii")).hexdigest()[:16]})
            self._note("done", step=aid, ms=row.get("ms"))
            self.current = None
            self.save()
            used += 1
            assess_kind = kind in ("text", "key", "launch_app", "focus_app",
                                   "browser_open", "clipboard_write",
                                   "copy_then_paste")
            if (early_assess and callable(verify_task)
                    and (assess_kind or len(self.completed) >= 2)):
                try:
                    after = self._observe(adapter)
                except Exception:  # noqa: BLE001
                    after = obs
                try:
                    verified_now = bool(verify_task(goal, list(self.evidence), after))
                except Exception:  # noqa: BLE001
                    verified_now = False
                if verified_now:
                    self.status = "done"
                    self._note("early_verified", step=aid)
                    self.save()
                    self._finish_focus(adapter, "done")
                    return self._result("done")
            if self.step_delay_ms > 0:
                time.sleep(self.step_delay_ms / 1000.0)
        if self.status == "cancelled":
            self._finish_focus(adapter, "cancelled")
            return self._result("cancelled")
        self.status = "failed"
        self._note("max_steps", max=self.max_steps)
        self.save()
        self._finish_focus(adapter, "max_steps")
        return self._result("max_steps")

    def _finish(self, adapter, verify_task) -> dict:
        if self.paused:
            self._finish_focus(adapter, "paused")
            return self._result("paused")
        verified = None
        if callable(verify_task):
            try:
                verified = bool(verify_task(self.goal, list(self.evidence),
                                            self.observation or {}))
            except Exception:  # noqa: BLE001
                verified = False
        if verified is True:
            self.status = "done"
        else:
            self.status = "unverified"
            self._note("unverified")
        self._finish_focus(adapter, self.status)
        self.save()
        return self._result(self.status)

    def _finish_focus(self, adapter, status: str) -> None:
        # Always release held modifiers/buttons after any terminal state so
        # the user's mouse/keyboard can never stay swallowed by a partial
        # synthetic gesture (cancel, fail, paused or done).
        try:
            rel = getattr(adapter, "release_inputs", None)
            if callable(rel):
                rel()
        except Exception:  # noqa: BLE001
            pass
        if not self.restore_focus:
            return
        try:
            fn = getattr(adapter, "restore_focus", None)
            if callable(fn) and self.previous_window:
                fn(self.previous_window)
                self._note("focus_restored", window=self.previous_window[:60],
                           status=status)
        except Exception:  # noqa: BLE001
            self._note("focus_restore_failed", status=status)

    def _result(self, status: str) -> dict:
        started = self._started_at
        duration_ms = None
        if started is not None:
            duration_ms = round(max(0.0,
                                    (float(self._now()) - started) * 1000.0), 1)
        obs = self.observation if isinstance(self.observation, dict) else {}
        return {"status": status, "goal": self.goal,
                "completed": list(self.completed),
                "steps": list(self.steps), "evidence": list(self.evidence),
                "yield_count": self.yield_count,
                "started_at": started, "duration_ms": duration_ms,
                "screen_width": obs.get("screen_width"),
                "screen_height": obs.get("screen_height"),
                "audit": list(self.audit[-30:]),
                "uncertain": any(s.get("uncertain") for s in self.steps)}
