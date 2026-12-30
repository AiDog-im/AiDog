"""mycore.voice_session — low-latency half-duplex realtime voice controller (voice car).

A voice session is a small, deterministic state machine wrapping the existing
STT (mycore.stt) and TTS (mycore.tts) engines plus the normal model loop:

    idle -> listening -> thinking -> speaking -> listening ...
                  ^            | barge-in/cancel
                  +-- interrupted / cancelled

Events are append-only and numbered so a polling client (console/Desktop) can
fetch only what changed since its cursor. The controller itself does NOT
touch audio devices; it accepts transcripts from STT and returns `speak`
events that the client synthesizes through the existing /api/say path.

Contracts:
  * barge-in cancels the running model turn immediately (`should_stop`);
  * steer queues a follow-up instruction while thinking;
  * cancel stops everything and returns to idle;
  * progress events are shapes only (stage/tool names), never prompt text;
  * one active turn per session; a closed session rejects events;
  * no external provider is hardcoded — the model/STT/TTS legs are the
    owner's existing configured ones, so the feature stays free.

English comments per repo i18n policy.
"""
from __future__ import annotations

import secrets
import threading
import time

STATES = ("idle", "listening", "thinking", "speaking", "interrupted",
          "cancelled", "closed")
NOISY_EVENT_LIMIT = 400
APPROVAL_TIMEOUT_SEC = 120.0


class VoiceSession:
    """One voice session (state machine + optional background turn runner)."""

    def __init__(self, session_id: str | None = None,
                 runner=None, now=None, approval_timeout: float | None = None) -> None:
        self.id = session_id or ("v" + secrets.token_hex(6))
        self.state = "idle"
        self.events: list[dict] = []
        self.runner = runner          # runner(text, should_stop, steer, emit) -> str
        self._lock = threading.RLock()
        self._seq = 0
        self._cancel = threading.Event()
        self._steer: list[str] = []
        self._thread: threading.Thread | None = None
        self._now = now or time.time
        self._pending_approval: dict | None = None
        self._approval_expired_info: dict | None = None
        self._turn_start: float | None = None
        self._turn_marks: dict = {}
        self._last_output_ts: float | None = None
        self._metrics: dict = {"turns": 0, "barge_count": 0,
                               "last": {}, "samples": []}
        try:
            timeout = float(approval_timeout) if approval_timeout is not None \
                else APPROVAL_TIMEOUT_SEC
        except (TypeError, ValueError):
            timeout = APPROVAL_TIMEOUT_SEC
        self.approval_timeout = timeout if timeout > 0 else 0.0
        self._emit("ready", {})

    # ------------------------------------------------------------ events --
    def _emit(self, kind: str, data: dict) -> dict:
        with self._lock:
            self._seq += 1
            ts = self._now()
            ev = {"seq": self._seq, "type": kind, "ts": ts,
                  "data": data}
            self._note_metric(kind, ts)
            self.events.append(ev)
            if len(self.events) > NOISY_EVENT_LIMIT:
                # Keep the first ready event and the newest tail.
                self.events = self.events[:1] + self.events[-NOISY_EVENT_LIMIT:]
            return ev

    def _note_metric(self, kind: str, ts: float) -> None:
        """Local timing samples (no text/content): first delta/sentence/reply
        and total turn milliseconds, kept to the newest 20 turns."""
        if kind in ("delta", "sentence", "reply", "speak", "stopped", "error"):
            self._last_output_ts = ts
        start = self._turn_start
        if start is None or ts < start:
            return
        ms = lambda: round((ts - start) * 1000.0, 1)
        marks = self._turn_marks
        if kind == "delta" and "first_delta_ms" not in marks:
            marks["first_delta_ms"] = ms()
        elif kind == "sentence" and "first_sentence_ms" not in marks:
            marks["first_sentence_ms"] = ms()
        elif kind in ("reply", "speak"):
            if "reply_ms" not in marks:
                marks["reply_ms"] = ms()
            if kind == "reply":
                marks["total_ms"] = ms()
                self._record_turn_metrics()
        elif kind in ("stopped", "error"):
            marks["total_ms"] = ms()
            self._record_turn_metrics()

    def _record_turn_metrics(self) -> None:
        marks = dict(self._turn_marks)
        if not marks:
            return
        self._metrics["last"] = marks
        self._metrics["samples"] = (self._metrics["samples"] + [marks])[-20:]
        self._turn_marks = {}

    def _expire_approval_locked(self) -> dict | None:
        info = self._pending_approval
        if not info:
            return None
        if self.approval_timeout <= 0:
            return None
        asked = float(info.get("asked_at") or 0.0)
        if self._now() - asked < self.approval_timeout:
            return None
        expired = dict(info)
        expired["decision"] = "timeout"
        self._pending_approval = None
        self._approval_expired_info = expired
        self._emit("approval_decision", expired)
        return expired

    def events_since(self, since: int = 0, limit: int = 200) -> dict:
        with self._lock:
            self._expire_approval_locked()
            rows = [e for e in self.events if e["seq"] > int(since or 0)]
            return {"session_id": self.id, "state": self.state,
                    "events": rows[:max(1, int(limit))],
                    "last_seq": self._seq,
                    "pending_approval": self._pending_approval,
                    "metrics": dict(self._metrics)}

    def snapshot(self) -> dict:
        with self._lock:
            self._expire_approval_locked()
            return {"session_id": self.id, "state": self.state,
                    "last_seq": self._seq,
                    "pending_approval": self._pending_approval,
                    "metrics": dict(self._metrics)}

    # ----------------------------------------------------------- lifecycle --
    def start_listening(self) -> dict:
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            if self.state in ("thinking",):
                return {"ok": False, "error": "busy_thinking"}
            self.state = "listening"
            self._emit("state", {"state": "listening"})
        return {"ok": True, "state": self.state}

    def close(self) -> dict:
        self.cancel("close")
        with self._lock:
            self.state = "closed"
            self._emit("closed", {})
        return {"ok": True, "state": self.state}

    def cancel(self, reason: str = "cancel") -> dict:
        self._cancel.set()
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            self.state = "cancelled"
            self._steer.clear()
            self._emit("stopped", {"reason": str(reason)[:40]})
        return {"ok": True, "state": self.state}

    def barge_in(self) -> dict:
        """The person spoke over the answer: stop the turn and listen."""
        self._cancel.set()
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            self.state = "interrupted"
            self._steer.clear()
            self._metrics["barge_count"] = int(self._metrics.get("barge_count") or 0) + 1
            if self._last_output_ts is not None:
                self._metrics.setdefault("last", {})["barge_after_output_ms"] = round(
                    max(0.0, (self._now() - self._last_output_ts) * 1000.0), 1)
            self._turn_start = None
            self._turn_marks = {}
            self._emit("interrupted", {"reason": "barge_in"})
            self.state = "listening"
            self._emit("state", {"state": "listening"})
        return {"ok": True, "state": self.state}

    def steer(self, text: str) -> dict:
        t = str(text or "").strip()
        if not t:
            return {"ok": False, "error": "empty_steer"}
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            if self.state not in ("thinking", "speaking"):
                return {"ok": False, "error": "not_in_turn"}
            self._steer.append(t[:2000])
            self._emit("steer_queued", {"chars": len(t)})
        return {"ok": True, "queued": len(self._steer)}

    def request_approval(self, plan_id: str, summary: str = "") -> dict:
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            self._expire_approval_locked()
            self._approval_expired_info = None
            asked = self._now()
            self._pending_approval = {"plan_id": str(plan_id)[:80],
                                      "summary": str(summary)[:160],
                                      "asked_at": asked}
            if self.approval_timeout > 0:
                self._pending_approval["expires_at"] = (
                    asked + self.approval_timeout)
            self._emit("approval_request", dict(self._pending_approval))
        return {"ok": True, "pending": True}

    def answer_approval(self, decision: str) -> dict:
        with self._lock:
            expired = self._expire_approval_locked()
            if expired:
                return {"ok": False, "error": "approval_expired",
                        "plan_id": expired.get("plan_id"),
                        "decision": "timeout"}
            if not self._pending_approval:
                old = self._approval_expired_info
                if old:
                    return {"ok": False, "error": "approval_expired",
                            "plan_id": old.get("plan_id"),
                            "decision": "timeout"}
                return {"ok": False, "error": "no_pending_approval"}
            if decision not in ("approve", "reject"):
                return {"ok": False, "error": "decision must be approve|reject"}
            info = dict(self._pending_approval)
            info["decision"] = decision
            self._pending_approval = None
            self._emit("approval_decision", info)
            return {"ok": True, **info}

    # ---------------------------------------------------------------- turn --
    def transcript(self, text: str) -> dict:
        """Final STT transcript: start one model turn asynchronously."""
        body = str(text or "").strip()
        if not body:
            return {"ok": False, "error": "empty_transcript"}
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            if self.state == "thinking":
                return {"ok": False, "error": "busy_thinking"}
            self._cancel = threading.Event()
            self._steer = []
            self.state = "thinking"
            self._turn_start = self._now()
            self._turn_marks = {}
            self._metrics["turns"] = int(self._metrics.get("turns") or 0) + 1
            self._emit("transcript", {"chars": len(body)})
            self._emit("progress", {"stage": "thinking"})
            runner = self.runner
            cancel = self._cancel
        if runner is None:
            with self._lock:
                self.state = "idle"
                self._emit("error", {"error": "no_runner"})
            return {"ok": False, "error": "no_runner"}

        def _stop() -> bool:
            return cancel.is_set()

        def _take_steer() -> list[str]:
            with self._lock:
                out = list(self._steer)
                self._steer.clear()
                return out

        def _emit_progress(kind: str, data: dict) -> None:
            # shapes only for progress; delta passes the streamed model text
            # (voice chat must speak early); sentence events are bounded too.
            if kind == "delta":
                piece = str((data or {}).get("text") or "")
                if piece:
                    self._emit("delta", {"text": piece[:400]})
                return
            if kind == "sentence":
                text = str((data or {}).get("text") or "").strip()
                if text:
                    self._emit("sentence", {"text": text[:4000]})
                return
            self._emit("progress", {"stage": str(data.get("stage") or kind)[:40],
                                    "tool": str(data.get("name") or "")[:60]})

        def _run() -> None:
            reply = ""
            stop = "final"
            try:
                out = runner(body, _stop, _take_steer, _emit_progress)
                if isinstance(out, dict):
                    reply = str(out.get("text") or "")
                    stop = str(out.get("stop") or "final")
                else:
                    reply = str(out or "")
            except Exception as e:  # noqa: BLE001
                stop = "error"
                reply = ""
                self._emit("error", {"error": type(e).__name__})
            with self._lock:
                if self.state == "closed":
                    return
                if cancel.is_set() or stop == "aborted":
                    if self.state not in ("cancelled",):
                        self.state = "interrupted"
                    self._emit("stopped", {"reason": "cancelled", "stop": stop})
                    if self.state != "closed":
                        self.state = "listening"
                        self._emit("state", {"state": "listening"})
                    return
                if stop == "final" and reply:
                    self.state = "speaking"
                    self._emit("reply", {"text": reply, "stop": stop})
                    self._emit("speak", {"text": reply})
                else:
                    self.state = "idle"
                    self._emit("error", {"error": stop})
        self._thread = threading.Thread(target=_run, daemon=True,
                                        name=f"voice-{self.id}")
        self._thread.start()
        return {"ok": True, "state": self.state, "session_id": self.id}

    def reply_done(self) -> dict:
        """The client finished playing the reply: back to listening."""
        with self._lock:
            if self.state == "closed":
                return {"ok": False, "error": "session_closed"}
            if self.state not in ("speaking", "interrupted"):
                return {"ok": False, "error": "not_speaking"}
            self.state = "listening"
            self._emit("state", {"state": "listening"})
        return {"ok": True, "state": self.state}

    def wait(self, timeout: float = 5.0) -> bool:
        t = self._thread
        if t is not None:
            t.join(timeout)
        return t is None or not t.is_alive()


_SESSIONS: dict[str, VoiceSession] = {}
_SESSION_LOCK = threading.Lock()
MAX_SESSIONS = 16


def get(session_id: str) -> VoiceSession | None:
    with _SESSION_LOCK:
        return _SESSIONS.get(str(session_id or ""))


def create(runner=None, session_id: str | None = None) -> VoiceSession:
    sess = VoiceSession(session_id=session_id, runner=runner)
    with _SESSION_LOCK:
        _SESSIONS[sess.id] = sess
        if len(_SESSIONS) > MAX_SESSIONS:
            for key in sorted(_SESSIONS)[:len(_SESSIONS) - MAX_SESSIONS]:
                old = _SESSIONS.pop(key, None)
                if old is not None:
                    old.close()
    return sess


def drop(session_id: str) -> bool:
    with _SESSION_LOCK:
        sess = _SESSIONS.pop(str(session_id or ""), None)
    if sess is not None:
        sess.close()
        return True
    return False
