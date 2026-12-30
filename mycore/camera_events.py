"""Optional local camera event log (SSOT Phase C E-CAM-1).

Off by default and strictly local: events store a short text label, source and
optional snapshot digest only -- never image bytes, never uploads, never
continuous recording or identity recognition. Retention is bounded and armed
only when the owner enables it; clear requires an explicit confirmation.
State lives in <state>/camera/events.json with 0600 atomic writes.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

FILE = "events.json"
DEFAULT_RETENTION = 40
MAX_RETENTION = 200
MAX_LABEL = 120
MAX_EVENTS_READ = 100
CLEAR_CONFIRM = "CLEAR camera_events"


class CameraEventError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _path(state_dir=None) -> Path:
    if state_dir is not None:
        base = Path(state_dir)
    else:
        from lib import profile_paths as pp
        base = pp.state_dir(Path(__file__).resolve().parent.parent)
    return base / "camera" / FILE


def _load(state_dir=None) -> dict:
    try:
        doc = json.loads(_path(state_dir).read_text(encoding="utf-8"))
        if isinstance(doc, dict):
            out = {"enabled": bool(doc.get("enabled")),
                   "retention": int(doc.get("retention") or DEFAULT_RETENTION),
                   "events": doc.get("events") if isinstance(doc.get("events"), list) else []}
            out["retention"] = max(1, min(MAX_RETENTION, out["retention"]))
            return out
    except (OSError, ValueError, TypeError):
        pass
    return {"enabled": False, "retention": DEFAULT_RETENTION, "events": []}


def _save(doc: dict, state_dir=None) -> None:
    p = _path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    tmp = p.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps({
            "enabled": bool(doc.get("enabled")),
            "retention": max(1, min(MAX_RETENTION, int(doc.get("retention") or DEFAULT_RETENTION))),
            "events": (doc.get("events") or [])[-MAX_RETENTION:]},
            ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def status(state_dir=None) -> dict:
    doc = _load(state_dir)
    return {"ok": True, "enabled": doc["enabled"], "retention": doc["retention"],
            "count": len(doc["events"]), "local_only": True,
            "uploads": False, "continuous_video": False,
            "face_recognition": False, "stores_image_bytes": False}


def configure(*, enabled: bool | None = None, retention: int | None = None,
              state_dir=None) -> dict:
    doc = _load(state_dir)
    if enabled is not None:
        doc["enabled"] = bool(enabled)
    if retention is not None:
        try:
            r = int(retention)
        except (TypeError, ValueError):
            raise CameraEventError("bad_retention") from None
        if not 1 <= r <= MAX_RETENTION:
            raise CameraEventError("bad_retention")
        doc["retention"] = r
        doc["events"] = doc["events"][-r:]
    _save(doc, state_dir)
    return status(state_dir)


def record_event(label: str, *, source: str = "camera", snapshot_digest: str = "",
                 now: float | None = None, state_dir=None) -> dict:
    text = " ".join(str(label or "").split())[:MAX_LABEL]
    if not text:
        raise CameraEventError("empty_label")
    doc = _load(state_dir)
    if not doc["enabled"]:
        raise CameraEventError("camera_events_disabled")
    stamp = round(float(now if now is not None else time.time()), 3)
    row = {"id": "cam_" + secrets.token_hex(4), "ts": stamp,
           "label": text, "source": str(source or "camera")[:40],
           "digest": str(snapshot_digest or "")[:128]}
    doc["events"].append(row)
    doc["events"] = doc["events"][-doc["retention"]:]
    _save(doc, state_dir)
    return {"ok": True, "event": row, "count": len(doc["events"])}


def list_events(*, limit: int = 20, state_dir=None) -> dict:
    doc = _load(state_dir)
    try:
        lim = max(1, min(MAX_EVENTS_READ, int(limit)))
    except (TypeError, ValueError):
        lim = 20
    return {"ok": True, "enabled": doc["enabled"],
            "retention": doc["retention"], "total": len(doc["events"]),
            "events": doc["events"][-lim:][::-1],
            "local_only": True, "uploads": False}


def clear_events(*, confirm: str = "", state_dir=None) -> dict:
    if str(confirm or "").strip() != CLEAR_CONFIRM:
        raise CameraEventError("confirmation_required")
    doc = _load(state_dir)
    removed = len(doc["events"])
    doc["events"] = []
    _save(doc, state_dir)
    return {"ok": True, "removed": removed, "enabled": doc["enabled"]}
