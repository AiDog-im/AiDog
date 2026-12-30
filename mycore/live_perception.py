"""Continuous local perception frames (SSOT Phase C E-SKY-9/10).

Each frame is a bounded text-only summary of the current screen: window
title, accessibility elements and a screenshot digest — never raw image
bytes. Frames carry a monotonic frame id and an epoch that changes only when
the window/title changes, so actions/approvals can bind to an exact frame
epoch. Storage is an in-memory ring (no disk writes, no network calls).
"""
from __future__ import annotations

import time

MAX_FRAMES = 30
MAX_ELEMENTS = 80


def _default_capture() -> dict:
    from mycore import desktop_takeover as dt
    return dt._default_observe()


class PerceptionStream:
    def __init__(self, *, capture_fn=None, now=None, max_frames=MAX_FRAMES,
                 redact_sensitive: bool = False):
        self._capture = capture_fn or _default_capture
        self._now = now or time.time
        self._max = max(1, min(int(max_frames or MAX_FRAMES), 200))
        self.redact_sensitive = bool(redact_sensitive)
        self.frames: list[dict] = []
        self.frame_id = 0
        self.epoch = 0
        self.paused = False
        self._last_key = None
        self.errors = 0

    def _sanitize(self, raw) -> dict:
        if not isinstance(raw, dict):
            raw = {}
        window = str(raw.get("window") or "")[:120]
        title = str(raw.get("title") or window)[:120]
        digest = str(raw.get("screenshot_digest") or "")[:128]
        rows = raw.get("elements") if isinstance(raw.get("elements"), list) else []
        elements = []
        for row in rows[:MAX_ELEMENTS]:
            if isinstance(row, dict):
                elements.append({"role": str(row.get("role") or "")[:40],
                                 "name": str(row.get("name") or "")[:120]})
        return {"window": window, "title": title,
                "screenshot_digest": digest, "elements": elements}

    def capture(self) -> dict | None:
        if self.paused:
            return None
        try:
            raw = self._capture()
        except Exception:  # noqa: BLE001
            self.errors += 1
            return None
        clean = self._sanitize(raw)
        if self.redact_sensitive:
            from mycore import computer_loop as cl
            if cl.sensitive_surface(clean):
                clean["elements"] = []
                clean["screenshot_digest"] = ""
        key = (clean["window"], clean["title"])
        self.frame_id += 1
        changed = key != self._last_key
        if changed:
            self.epoch += 1
            self._last_key = key
        frame = {"frame_id": self.frame_id, "epoch": self.epoch,
                 "ts": round(float(self._now()), 3), "changed": changed,
                 **clean}
        self.frames = (self.frames + [frame])[-self._max:]
        return dict(frame)

    def latest(self) -> dict | None:
        return dict(self.frames[-1]) if self.frames else None

    def since(self, frame_id: int = 0, limit: int = 20) -> list[dict]:
        try:
            fid = int(frame_id or 0)
        except (TypeError, ValueError):
            fid = 0
        rows = [f for f in self.frames if int(f.get("frame_id") or 0) > fid]
        return [dict(f) for f in rows[:max(1, min(int(limit or 20), 100))]]

    def pause(self) -> dict:
        self.paused = True
        return self.status()

    def resume(self) -> dict:
        self.paused = False
        return self.status()

    def clear(self) -> dict:
        self.frames = []
        self._last_key = None
        return self.status()

    def status(self) -> dict:
        from mycore import computer_loop as cl
        latest = self.latest()
        blocked = cl.sensitive_surface(latest) if latest else ""
        return {"ok": True, "paused": self.paused,
                "frame_id": self.frame_id, "epoch": self.epoch,
                "frames": len(self.frames), "errors": self.errors,
                "sensitive": bool(blocked), "sensitive_match": blocked,
                "latest": latest}
