"""mycore.eventbatch — bounded batch window for short-lived inbound events (P2-6).

When `scheduler.batch_window_sec > 0`, events arriving for the same key inside
one short window are merged into ONE run instead of one run per event (a burst
of webhook events becomes one model turn). Default is 0 = off (every event is
handled immediately, exactly as before).

Contracts:
  * bounded: at most `batch_max` events per batch; excess starts a new batch;
  * one runner per key; concurrent callers wait for the shared result and are
    answered honestly (merged_count tells them how many events rode along);
  * a runner exception is reported to every waiter, never hangs forever;
  * works with an injectable runner and clock for tests.

English comments per repo i18n policy.
"""
from __future__ import annotations

import threading
import time

DEFAULTS = {"jitter_sec": 0, "batch_window_sec": 0, "batch_max": 20}
MAX_BATCH_WINDOW = 30.0
MAX_BATCH = 50
MAX_JITTER = 600


def settings_block(raw: object) -> tuple[dict, str]:
    """Validate the settings `scheduler` partition (jitter + batch)."""
    if raw is None:
        return dict(DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULTS), "scheduler must be an object"
    out = dict(DEFAULTS)
    for key, val in raw.items():
        if key not in DEFAULTS:
            return out, f"unknown scheduler key: {key}"
        if key == "jitter_sec":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 0 <= val <= MAX_JITTER:
                return out, f"scheduler.jitter_sec must be an integer in 0..{MAX_JITTER}"
            out[key] = val
        elif key == "batch_window_sec":
            if isinstance(val, bool) or not isinstance(val, (int, float)) \
                    or not 0 <= val <= MAX_BATCH_WINDOW:
                return out, (f"scheduler.batch_window_sec must be a number in "
                             f"0..{int(MAX_BATCH_WINDOW)}")
            out[key] = float(val)
        elif key == "batch_max":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 1 <= val <= MAX_BATCH:
                return out, f"scheduler.batch_max must be an integer in 1..{MAX_BATCH}"
            out[key] = val
    return out, ""


def read_settings() -> dict:
    """Read the live `scheduler` settings block (fail-soft defaults)."""
    try:
        import json
        from lib import profile_paths as pp
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        out, err = settings_block(doc.get("scheduler") if isinstance(doc, dict)
                                  else None)
        return out if not err else dict(DEFAULTS)
    except Exception:  # noqa: BLE001
        return dict(DEFAULTS)


def merge_events(items: list) -> str:
    """Merge a batch of event texts into one bounded prompt block."""
    clean = [str(x).strip() for x in items if str(x or "").strip()]
    if not clean:
        return ""
    if len(clean) == 1:
        return clean[0]
    lines = [f"[{len(clean)} events arrived in one batch window]"]
    for i, text in enumerate(clean, 1):
        lines.append(f"{i}. {text[:2000]}")
    lines.append("Handle these events together in one run and reply once.")
    return "\n".join(lines)


class Batcher:
    """One per-key batch window with a single runner per key."""

    def __init__(self, window_sec: float, runner, max_batch: int = 20,
                 max_wait: float = 120.0) -> None:
        self.window = max(0.0, min(MAX_BATCH_WINDOW, float(window_sec or 0)))
        self.runner = runner
        self.max_batch = max(1, min(MAX_BATCH, int(max_batch or 20)))
        self.max_wait = float(max_wait)
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}

    def submit(self, key: str, text: str) -> dict:
        """Submit one event; blocks until its batch result is ready."""
        if self.window <= 0:
            return self._run_direct(key, [text])
        with self._lock:
            st = self._state.get(key)
            if st is not None and st.get("flushing"):
                st = None
            if st is None:
                st = {"items": [], "flushing": False, "result": None,
                      "done": threading.Event(), "thread": None}
                self._state[key] = st
            st["items"].append(str(text))
            if len(st["items"]) >= self.max_batch and not st["flushing"]:
                self._start_flush(key, st)
            elif not st["flushing"]:
                self._start_timer(key, st)
            done = st["done"]
        finished = done.wait(self.max_wait)
        result = st.get("result") if isinstance(st.get("result"), dict) else {}
        if not finished and not result:
            return {"ok": False, "error": "batch_timeout", "merged_count": 0}
        return dict(result)

    def _run_direct(self, key: str, items: list) -> dict:
        try:
            out = self.runner(key, merge_events(items), items)
            return out if isinstance(out, dict) else {"ok": True, "reply": str(out)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": type(e).__name__}

    def _start_timer(self, key: str, st: dict) -> None:
        def _timer():
            time.sleep(self.window)
            with self._lock:
                cur = self._state.get(key)
                if cur is not st or cur.get("flushing"):
                    return
                self._start_flush(key, cur)
        t = threading.Thread(target=_timer, daemon=True,
                             name="eventbatch-timer")
        st["thread"] = t
        t.start()

    def _start_flush(self, key: str, st: dict) -> None:
        st["flushing"] = True
        items = list(st["items"])
        st["items"] = []
        done = st["done"]

        def _flush():
            try:
                out = self.runner(key, merge_events(items), items)
                if not isinstance(out, dict):
                    out = {"ok": True, "reply": str(out)}
            except Exception as e:  # noqa: BLE001
                out = {"ok": False, "error": type(e).__name__}
            out = dict(out)
            out["merged_count"] = len(items)
            with self._lock:
                st["result"] = out
                st["flushing"] = False
                done.set()
                # If new items arrived while flushing, start their window.
                if st["items"]:
                    fresh = {"items": st["items"], "flushing": False,
                             "result": None, "done": threading.Event(),
                             "thread": None}
                    self._state[key] = fresh
                    self._start_timer(key, fresh)
                else:
                    # Keep the completed state briefly for waiters; drop if
                    # nobody has observed it by the next submission.
                    pass
            if not st["items"]:
                with self._lock:
                    if self._state.get(key) is st:
                        self._state[key] = None
        threading.Thread(target=_flush, daemon=True,
                         name="eventbatch-flush").start()
