"""mycore.subagent_durable — durable sub-agent task state and auto-resume (P1-2).

prior art-style durable subagents: when the owner opts in (`mycore.subagent.
auto_resume = true`), every delegated task keeps a minimal, resumable record
under `<state>/subagent_runs/` — its task brief, model/role/tool grants, the
message list as it last stood, attempts and spend counters. A task that stops
for a recoverable reason (model error, deadline, budget segment or process
restart) is continued automatically, bounded by `auto_resume_max` attempts and
the optional token spend ceiling. Operator STOP is never resumed.

Security / honesty contracts:
  * records live in the profile state root with mode 0600; nothing is echoed
    to logs or returned to the parent (only counts and ids in summaries);
  * a missing/unreadable store degrades to "durable off", never a crash;
  * budget ceilings are enforced BEFORE a model call and after usage is known,
    fail-closed: an exhausted task stops with stop="spend_ceiling";
  * files are bounded (trim oldest messages only if a record exceeds the cap).

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402

RECORD_MAX_CHARS = 400_000
RETENTION_SEC = 7 * 86400
DEFAULTS = {
    "auto_resume": False,       # opt-in durable state + continuation
    "auto_resume_max": 2,       # continuation attempts per task
    "spend_ceiling_tokens": 0,  # total fan-out tokens, 0 = off
    "max_queue": 0,             # rolling window: extra queued tasks, 0 = off
}
_LIMITS = {"auto_resume_max": (1, 5), "spend_ceiling_tokens": (0, 5_000_000),
           "max_queue": (0, 32)}
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")


def settings() -> dict:
    """Read the top-level `delegation` durable keys lazily, clamped, fail-soft."""
    out = dict(DEFAULTS)
    try:
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        blk = doc.get("delegation") if isinstance(doc, dict) else None
        if isinstance(blk, dict):
            if isinstance(blk.get("auto_resume"), bool):
                out["auto_resume"] = blk["auto_resume"]
            for key, (lo, hi) in _LIMITS.items():
                v = blk.get(key)
                if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi:
                    out[key] = v
    except Exception:  # noqa: BLE001 — defaults
        pass
    return out


def store_dir() -> Path:
    return pp.state_dir(pp.REPO) / "subagent_runs"


def _path(run_id: str) -> Path | None:
    clean = str(run_id or "")
    if not _ID_RE.match(clean) or ".." in clean:
        return None
    return store_dir() / f"{clean}.json"


def _write(record: dict) -> bool:
    path = _path(str(record.get("id") or ""))
    if path is None:
        return False
    try:
        payload = json.dumps(record, ensure_ascii=False)
        if len(payload) > RECORD_MAX_CHARS:
            msgs = list(record.get("messages") or [])
            # Drop the oldest non-system rows until the record fits again.
            while len(msgs) > 3 and len(payload) > RECORD_MAX_CHARS:
                idx = next((i for i, m in enumerate(msgs)
                            if m.get("role") != "system"), 0)
                msgs.pop(idx)
                record = dict(record, messages=msgs)
                payload = json.dumps(record, ensure_ascii=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(path)
        return True
    except Exception:  # noqa: BLE001 — durability is best-effort
        return False


def new_id(fleet_id: str, clone: int, task: str) -> str:
    import hashlib
    digest = hashlib.sha256(str(task).encode("utf-8")).hexdigest()[:10]
    raw = f"{fleet_id}-c{int(clone)}-{digest}"
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", raw)
    return clean[:96]


def record_start(run_id: str, task: str, model: str | None, role: str | None,
                 tools: list[str], messages: list[dict], *, fleet: str = "",
                 clone: int = 1, spent_in: int = 0, spent_out: int = 0,
                 attempts: int = 0) -> dict:
    now = time.time()
    rec = {"id": run_id, "task": task[:4000], "model": model,
           "role": role, "tools": list(tools or []),
           "messages": list(messages or []), "status": "running",
           "attempts": int(attempts), "spent_in": int(spent_in),
           "spent_out": int(spent_out), "fleet": fleet, "clone": int(clone),
           "created": now, "updated": now, "error": ""}
    _write(rec)
    return rec


def record_update(run_id: str, **fields) -> dict | None:
    rec = load(run_id)
    if rec is None:
        return None
    rec.update(fields)
    rec["updated"] = time.time()
    _write(rec)
    return rec


def load(run_id: str) -> dict | None:
    path = _path(run_id)
    if path is None:
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and doc.get("id") else None
    except Exception:  # noqa: BLE001
        return None


def list_records(now: float | None = None, prune: bool = False) -> list[dict]:
    now = time.time() if now is None else now
    out: list[dict] = []
    root = store_dir()
    if not root.is_dir():
        return out
    for path in sorted(root.glob("*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(doc, dict) or not doc.get("id"):
            continue
        age = now - float(doc.get("updated") or 0)
        if prune and age > RETENTION_SEC:
            try:
                path.unlink()
            except OSError:
                pass
            continue
        out.append(doc)
    return out


def pending(now: float | None = None) -> list[dict]:
    """Resumable records: interrupted/pending and under the attempt bound."""
    cfg = settings()
    limit = int(cfg["auto_resume_max"])
    rows = []
    for rec in list_records(now, prune=True):
        status = str(rec.get("status") or "")
        if status == "running":
            continue                      # live owner (or reconciled elsewhere)
        if status in ("pending", "interrupted", "model_error", "deadline",
                      "max_iters", "error") \
                and int(rec.get("attempts") or 0) < limit:
            rows.append(rec)
    return rows


def summary() -> dict:
    rows = list_records(prune=False)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "unknown")
        by[st] = by.get(st, 0) + 1
    return {"total": len(rows), "by_status": by, "pending": len(pending()),
            "auto_resume": bool(settings().get("auto_resume"))}


def reconcile_running(now: float | None = None) -> int:
    """Mark records left `running` by a dead process as interrupted."""
    changed = 0
    for rec in list_records(now, prune=False):
        if rec.get("status") != "running":
            continue
        # If the record is older than the running threshold assume interrupted;
        # a live task updates its record on every model call.
        if (now or time.time()) - float(rec.get("updated") or 0) > 300:
            rec["status"] = "interrupted"
            rec["updated"] = time.time()
            _write(rec)
            changed += 1
    return changed
