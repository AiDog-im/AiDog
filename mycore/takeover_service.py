"""Desktop takeover manager + model planner (SSOT Phase C E-SKY-1/4/8).

Wraps TakeoverJob/DesktopAdapter in a single-active-job service for the
console HTTP surface. A model planner proposes one JSON action at a time
from the bounded observation (window, accessibility elements, step history);
the loop validates it, binds it to the observation epoch, and executes via
DesktopAdapter. Pausing/yielding/cancelling/steering all flow through the
job state machine so the UI and voice channel share one source of truth.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from mycore import computer_loop as cloop
from mycore import desktop_takeover as dtake


class PlannerError(ValueError):
    pass


PLAN_SYSTEM = (
    "You are AiDog operating the owner's desktop through a bounded loop. "
    "Reply ONLY one JSON object. Either {\"done\": true} when the goal is "
    "verified complete, or {\"action\": {...}} with one action from: click/"
    "double_click/right_click/middle_click {x,y}, scroll {x?,y?,delta}, key "
    "{combo}, text {text}, drag {x,y,x2,y2}, focus_app/launch_app {app}, "
    "wait {ms}. Use coordinates from the current screen description; never "
    "operate password managers, banking/payment or system security surfaces. "
    "Do not repeat already completed actions. Be concise."
)


def _extract_json(text: str) -> dict:
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        doc = json.loads(raw)
    except Exception:
        i, j = raw.find("{"), raw.rfind("}")
        if i < 0 or j <= i:
            raise PlannerError("invalid_plan") from None
        try:
            doc = json.loads(raw[i:j + 1])
        except Exception:
            raise PlannerError("invalid_plan") from None
    if not isinstance(doc, dict):
        raise PlannerError("invalid_plan")
    return doc


def plan_with_model(goal: str, obs: dict, completed: list,
                    steps: list, *, client=None, cfg=None) -> dict:
    """Ask the configured model for the next bounded action."""
    if client is None:
        from mycore import cli, model
        cfg = cfg or cli.resolve_model_config()
        client = model.ChatClient(cfg, chat_key="computer")
    obs_brief = {
        "window": str(obs.get("window") or "")[:120],
        "title": str(obs.get("title") or "")[:120],
        "elements": (obs.get("elements") or [])[:50] if isinstance(obs.get("elements"), list) else [],
        "epoch": obs.get("epoch"),
    }
    hist = []
    for row in (steps or [])[-8:]:
        if isinstance(row, dict):
            hist.append({"id": row.get("id"), "kind": row.get("kind"),
                         "status": row.get("status")})
    payload = {"goal": str(goal or "")[:400],
               "completed": list(completed or [])[-30:],
               "history": hist, "observation": obs_brief}
    user_content = json.dumps(payload, ensure_ascii=False)
    shot_path = str(obs.get("screenshot_path") or "").strip()
    if shot_path:
        try:
            from pathlib import Path as _P
            from mycore import screensense as _ss
            sp = _P(shot_path)
            if sp.is_file() and 0 < sp.stat().st_size <= 4 * 1024 * 1024:
                raw = sp.read_bytes()
                if raw.startswith(b"\x89PNG") or raw.startswith(b"\xff\xd8"):
                    user_content = [
                        {"type": "text", "text": user_content},
                        {"type": "image_url",
                         "image_url": {"url": _ss._data_url(raw)}},
                    ]
        except Exception:  # noqa: BLE001 — visual payload is optional
            pass
    messages = [
        {"role": "system", "content": PLAN_SYSTEM},
        {"role": "user", "content": user_content},
    ]
    doc = client.chat(messages, tools=None)
    text = ""
    try:
        choices = doc.get("choices") if isinstance(doc, dict) else None
        if choices:
            text = str((choices[0].get("message") or {}).get("content") or "")
    except Exception:  # noqa: BLE001
        text = ""
    parsed = _extract_json(text)
    if parsed.get("done") is True:
        return {"done": True}
    action = parsed.get("action")
    if not isinstance(action, dict):
        action = parsed if ("kind" in parsed or "type" in parsed) else None
    if not isinstance(action, dict):
        raise PlannerError("invalid_plan")
    kind = str(action.get("kind") or action.get("type") or "")
    if kind not in ("click", "double_click", "right_click", "middle_click",
                    "scroll", "key", "text", "drag", "focus_app",
                    "launch_app", "wait", "screenshot"):
        raise PlannerError("unsupported_action")
    out = dict(action)
    out["kind"] = kind
    return out


class TakeoverService:
    """One active takeover job at a time (thread-safe control surface)."""

    def __init__(self, *, state_dir=None, now=None, adapter_factory=None,
                 planner=None):
        self._lock = threading.RLock()
        self._job: cloop.TakeoverJob | None = None
        self._adapter = None
        self._planner = planner
        self._thread = None
        self._resume = threading.Event()
        self._state_dir = state_dir
        self._now = now or time.time
        self._adapter_factory = adapter_factory or dtake.DesktopAdapter
        self._last: dict | None = None
        self._perception = None

    # ------------------------------------------------------------- status --
    def _prefs(self) -> dict:
        try:
            from mycore import takeover_config as _tc
            return _tc.load(self._state_dir)
        except Exception:  # noqa: BLE001
            return {}

    def status(self) -> dict:
        prefs = self._prefs()
        with self._lock:
            job = self._job
            pst = None
            if self._perception is not None:
                ps = self._perception.status()
                pst = {"frame_id": ps.get("frame_id"), "epoch": ps.get("epoch"),
                       "frames": ps.get("frames"), "sensitive": ps.get("sensitive"),
                       "latest": ps.get("latest")}
            if job is None:
                return {"ok": True, "active": False, "status": "idle",
                        "goal": "", "steps": [], "evidence": [],
                        "audit": [], "yield_count": 0, "uncertain": False,
                        "prefs": prefs, "perception": pst}
            res = job._result(job.status)
            return {"ok": True, "active": bool(job.status in (
                        "running", "paused", "listening")),
                    "paused": job.paused, "pause_reason": job.pause_reason,
                    "steer": job.steer_text, **res, "prefs": prefs,
                    "perception": pst}

    # -------------------------------------------------------------- start --
    def start(self, goal: str, *, max_steps: int | None = None, adapter=None,
              planner=None, background: bool = True) -> dict:
        text = str(goal or "").strip()
        if not text or len(text) > 500:
            return {"ok": False, "error": "goal must be 1..500 characters"}
        prefs = self._prefs()
        if prefs.get("capture_enabled") is False:
            return {"ok": False, "error": "capture_disabled"}
        if max_steps is None:
            try:
                max_steps = int(prefs.get("max_steps", 20))
            except (TypeError, ValueError):
                max_steps = 20
        if isinstance(max_steps, bool) or not isinstance(max_steps, int) \
                or not 1 <= max_steps <= 100:
            return {"ok": False, "error": "max_steps must be 1..100"}
        with self._lock:
            if self._job and self._job.status in ("running", "paused"):
                return {"ok": False, "error": "already_running"}
            adapter = adapter or self._adapter_factory()
            plan = planner or self._planner or plan_with_model
            from mycore import live_perception as _lp
            obs_holder = {"obs": None}
            perc = _lp.PerceptionStream(
                capture_fn=lambda: obs_holder["obs"] or {"window": "", "title": ""},
                now=self._now,
                redact_sensitive=prefs.get("privacy_pause", True) is not False)
            self._perception = perc
            base_plan = plan
            def plan_wrapped(goal, obs, completed, steps, _p=base_plan,
                             _perc=perc, _h=obs_holder):
                _h["obs"] = obs
                _perc.capture()
                return _p(goal, obs, completed, steps)
            plan = plan_wrapped
            job = cloop.TakeoverJob(
                text, state_dir=self._state_dir, max_steps=max_steps, now=self._now,
                restore_focus=prefs.get("restore_focus", True) is not False,
                step_delay_ms=int(prefs.get("step_delay_ms", 0) or 0))
            self._job = job
            self._adapter = adapter
            self._planner = plan
            self._resume.clear()
        if not background:
            res = self._drive(job, adapter, plan)
            return {"ok": True, **res}
        self._thread = threading.Thread(
            target=self._drive, args=(job, adapter, plan),
            daemon=True, name="aidog-takeover")
        self._thread.start()
        return {"ok": True, "active": True, "status": "running",
                "goal": text}

    def _desktop_approval(self, action: dict, obs: dict) -> bool:
        try:
            from mycore import broker as B
            aid = str(action.get("id") or "step")[:30]
            safe_ref = "".join(c if (c.isalnum() or c in "_.:-") else "_"
                               for c in ("desk-" + aid))[:64]
            adig = cloop.action_digest(action)
            digest = B.digest_of({"action": adig,
                                  "window": str(obs.get("window") or ""),
                                  "title": str(obs.get("title") or "")})
            try:
                B.consume("desktop-action", safe_ref, digest,
                          state_dir=self._state_dir)
                return True
            except B.BrokerError:
                pass
            try:
                B.request("desktop-action", safe_ref, digest,
                          "Desktop action needs approval: " + str(action.get("kind") or ""),
                          state_dir=self._state_dir)
            except B.BrokerError:
                pass
            return False
        except Exception:  # noqa: BLE001
            return False

    def _drive(self, job, adapter, planner) -> dict:
        last = None
        while True:
            stop_watch = threading.Event()
            watcher = None
            if hasattr(adapter, "human_input_since"):
                def _watch():
                    while not stop_watch.is_set():
                        if job.status == "running" and not job.paused:
                            try:
                                if job._human_took_over(adapter):
                                    job.notify_user_activity("user", adapter)
                                    jc = getattr(adapter, "cancel_injections", None)
                                    if callable(jc):
                                        jc()
                                    return
                            except Exception:  # noqa: BLE001
                                pass
                        stop_watch.wait(0.05)
                watcher = threading.Thread(target=_watch, daemon=True,
                                           name="aidog-takeover-yield")
                watcher.start()
            res = job.run(adapter, planner,
                          verify_action=adapter.verify_action,
                          verify_task=getattr(adapter, "verify_task", None),
                          approve_fn=self._desktop_approval)
            stop_watch.set()
            if watcher is not None:
                watcher.join(timeout=0.3)
            last = res
            if res.get("status") == "paused":
                prefs = self._prefs()
                auto = (prefs.get("auto_resume") == "auto"
                        and job.pause_reason in ("user", "input"))
                if auto:
                    # Wait until the person stops touching the machine (marker
                    # stable for 0.4s), bounded to 5s, then resume.
                    deadline = time.time() + 5.0
                    while time.time() < deadline and job.status == "paused":
                        time.sleep(0.4)
                        if not job._human_took_over(adapter):
                            nd = getattr(adapter, "note_action_done", None)
                            if callable(nd):
                                try: nd()
                                except Exception: pass
                            job.resume()
                            break
                if job.status == "paused":
                    self._resume.wait(timeout=3600)
                    if job.status == "cancelled" or not self._resume.is_set():
                        if job.status != "cancelled":
                            job.cancel("paused_timeout")
                        break
                    self._resume.clear()
                    if job.status == "paused":
                        job.resume()
                continue
            break
        with self._lock:
            self._last = last
        return {"status": last.get("status"), "goal": last.get("goal"),
                "completed": last.get("completed"), "steps": last.get("steps"),
                "evidence": last.get("evidence"), "audit": last.get("audit"),
                "uncertain": last.get("uncertain")}

    # ------------------------------------------------------------ control --
    def control(self, action: str, *, text: str = "") -> dict:
        action = str(action or "").strip().lower()
        with self._lock:
            job = self._job
            adapter = self._adapter
            if job is None:
                return {"ok": False, "error": "no_job"}
            if action == "status":
                return self.status()
            if action == "pause":
                if job.status not in ("running", "listening"):
                    return {"ok": False, "error": "not_running"}
                return job.notify_user_activity("manual", adapter)
            if action == "yield":
                if job.status not in ("running", "listening"):
                    return {"ok": False, "error": "not_running"}
                if adapter is not None:
                    try:
                        adapter.cancel_injections()
                    except Exception:  # noqa: BLE001
                        pass
                return job.notify_user_activity("user", adapter)
            if action == "resume":
                if job.status != "paused":
                    return {"ok": False, "error": "not_paused"}
                if adapter is not None:
                    nd = getattr(adapter, "note_action_done", None)
                    if callable(nd):
                        try: nd()
                        except Exception: pass
                self._resume.set()
                return {"ok": True, "status": "resuming"}
            if action == "cancel":
                if job.status in ("done", "cancelled"):
                    return {"ok": False, "error": "job_finished"}
                job.cancel("operator")
                if adapter is not None:
                    try:
                        adapter.cancel_injections()
                    except Exception:  # noqa: BLE001
                        pass
                self._resume.set()
                return {"ok": True, "status": "cancelled"}
            if action == "steer":
                if not str(text or "").strip() or len(str(text)) > 500:
                    return {"ok": False, "error": "text must be 1..500 characters"}
                out = job.steer(text)
                if job.paused:
                    self._resume.set()
                return out
            return {"ok": False, "error": "action must be status|pause|yield|resume|cancel|steer"}


_CANCEL_WORDS = ("\u505c\u6b62", "\u522b\u505a\u4e86", "\u4e0d\u8981\u505a\u4e86",
                 "\u522b\u5199\u4e86", "\u4e0d\u8981\u5199\u4e86",
                 "\u522b\u53d1\u4e86", "\u4e0d\u8981\u53d1\u4e86",
                 "\u522b\u53d1", "\u4e0d\u8981\u53d1",
                 "\u522b\u5f04\u4e86", "\u53d6\u6d88",
                 "stop", "cancel", "abort")
_PAUSE_WORDS = ("\u6682\u505c", "\u7b49\u4e00\u4e0b", "\u5148\u505c",
                "pause", "hold on")
_RESUME_WORDS = ("\u7ee7\u7eed", "\u63a5\u7740\u505a", "continue", "resume")


def voice_command(text: str) -> dict:
    """Classify a voice utterance for an active takeover job.

    Returns {"action": "cancel"|"pause"|"resume"|"steer", "text": ...} or {}
    when the utterance is empty. Explicit stop/pause/resume keywords win;
    any other utterance becomes a steer (goal change) for the running job.
    """
    raw = str(text or "").strip()
    if not raw:
        return {}
    low = raw.lower()
    for word in _CANCEL_WORDS:
        if word in low:
            return {"action": "cancel", "text": raw[:500]}
    for word in _PAUSE_WORDS:
        if word in low:
            return {"action": "pause", "text": raw[:500]}
    for word in _RESUME_WORDS:
        if word in low:
            return {"action": "resume", "text": raw[:500]}
    return {"action": "steer", "text": raw[:500]}


_SERVICE = TakeoverService()
_LOCK = threading.Lock()


def get_service() -> TakeoverService:
    return _SERVICE
