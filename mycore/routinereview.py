"""mycore.routinereview — automation instruction review suggestions (P2-7).

After a scheduled job runs enough times (`routinereview.min_runs`, default 3,
configurable), this module inspects its run/failure counters and proposes a
clearer instruction for the owner to approve. Nothing is modified silently:
the proposal waits in `<state>/automation_reviews.json` until the owner
approves it from the console (Bearer route), which applies it through the
scheduler's own registry.

The suggestion itself is deterministic and bounded:
  * repeated-timeout/high-failure jobs get a shorter, outcome-focused text;
  * long or noisy prompts get an explicit "reply only when something changed"
    line instead of appended boilerplate;
  * the original text is kept as `previous_text` for audit.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402
from .redact import mask_secrets

STATS_FILE = "automation_stats.json"
REVIEWS_FILE = "automation_reviews.json"
DEFAULTS = {"enabled": True, "min_runs": 3}
MAX_TEXT = 1200
MAX_PENDING = 16
MAX_REVIEWS = 48


def read_settings() -> dict:
    out = dict(DEFAULTS)
    try:
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        blk = doc.get("routinereview") if isinstance(doc, dict) else None
        if isinstance(blk, dict):
            if isinstance(blk.get("enabled"), bool):
                out["enabled"] = blk["enabled"]
            if isinstance(blk.get("min_runs"), int) and not isinstance(
                    blk.get("min_runs"), bool) and 1 <= blk["min_runs"] <= 50:
                out["min_runs"] = blk["min_runs"]
    except Exception:  # noqa: BLE001
        pass
    return out


def settings_block(raw: object) -> tuple[dict, str]:
    if raw is None:
        return dict(DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULTS), "routinereview must be an object"
    out = dict(DEFAULTS)
    for key, val in raw.items():
        if key not in DEFAULTS:
            return out, f"unknown routinereview key: {key}"
        if key == "enabled":
            if not isinstance(val, bool):
                return out, "routinereview.enabled must be true|false"
            out[key] = val
        elif key == "min_runs":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 1 <= val <= 50:
                return out, "routinereview.min_runs must be an integer in 1..50"
            out[key] = val
    return out, ""


def _stats_path() -> Path:
    return pp.state_dir(pp.REPO) / STATS_FILE


def _reviews_path() -> Path:
    return pp.state_dir(pp.REPO) / REVIEWS_FILE


def load_stats() -> dict:
    try:
        doc = json.loads(_stats_path().read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_stats(doc: dict) -> None:
    try:
        path = _stats_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=True, indent=1)[:200000],
                        encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def load_reviews() -> list[dict]:
    try:
        doc = json.loads(_reviews_path().read_text(encoding="utf-8"))
        return [r for r in doc if isinstance(r, dict) and r.get("id")] \
            if isinstance(doc, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_reviews(rows: list[dict]) -> None:
    path = _reviews_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = [r for r in rows if r.get("status") == "pending"][:MAX_PENDING]
    done = [r for r in rows if r.get("status") != "pending"][:MAX_REVIEWS]
    path.write_text(json.dumps((pending + done)[:MAX_REVIEWS],
                               ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _clean(text: object, limit: int) -> str:
    masked, _ = mask_secrets(" ".join(str(text or "").split()))
    return masked[:limit]


def improve_text(job: dict, stats: dict) -> tuple[str, str]:
    """Deterministic instruction improvement -> (suggested_text, reason)."""
    original = str(job.get("text") or "").strip()
    fires = int(stats.get("fires") or 0)
    fails = int(stats.get("failures") or 0)
    if fires > 0 and fails / max(1, fires) >= 0.5:
        base = original[:MAX_TEXT - 140]
        return (base + "\n\nReport the concrete result in one short line. "
                "If the same failure repeats, say what is blocking instead of "
                "retrying silently."), "high failure rate — outcome-focused text"
    if len(original) > 600:
        base = original[:MAX_TEXT - 140]
        return (base + "\n\nReply only when something changed; keep it "
                "under three short lines."), "long instruction — concise reply"
    if fires >= 3:
        return (original + "\n\nKeep the answer short and factual; skip "
                "unnecessary detail."), "routine review after repeated runs"
    return original, "no change needed"


def note_run(job: dict, ok: bool, now: float | None = None) -> dict | None:
    """Record one run; create a review suggestion once the threshold hits."""
    cfg = read_settings()
    if not cfg["enabled"]:
        return None
    jid = str(job.get("id") or "")
    if not jid:
        return None
    now = time.time() if now is None else float(now)
    stats_doc = load_stats()
    st = stats_doc.get(jid) if isinstance(stats_doc.get(jid), dict) else {}
    st["fires"] = int(st.get("fires") or 0) + 1
    st["failures"] = int(st.get("failures") or 0) + (0 if ok else 1)
    st["last_run"] = now
    st["text"] = _clean(job.get("text") or "", 200)
    stats_doc[jid] = st
    _save_stats(stats_doc)
    if st["fires"] < int(cfg["min_runs"]):
        return None
    reviews = load_reviews()
    for r in reviews:
        if r.get("job_id") == jid and r.get("status") == "pending":
            return r
        if r.get("job_id") == jid and int(r.get("at_runs") or 0) >= st["fires"]:
            return None
    suggested, reason = improve_text(job, st)
    original = str(job.get("text") or "").strip()
    if suggested.strip() == original.strip():
        return None
    card = {"id": f"ar_{int(now)}-{secrets.token_hex(4)}",
            "job_id": jid, "at_runs": st["fires"],
            "fires": st["fires"], "failures": st["failures"],
            "reason": reason,
            "previous_text": _clean(original, MAX_TEXT),
            "suggested_text": _clean(suggested, MAX_TEXT),
            "status": "pending", "created": now, "updated": now}
    _save_reviews([card] + reviews)
    return card


def get_review(review_id: str) -> dict | None:
    return next((r for r in load_reviews() if r.get("id") == review_id), None)


def list_reviews(limit: int = 30) -> list[dict]:
    return load_reviews()[:max(1, int(limit))]


def reject(review_id: str, now: float | None = None) -> tuple[dict | None, str]:
    rows = load_reviews()
    card = next((r for r in rows if r.get("id") == review_id), None)
    if card is None:
        return None, "unknown review"
    if card.get("status") != "pending":
        return None, f"review is already {card.get('status')}"
    card["status"] = "rejected"
    card["updated"] = time.time() if now is None else now
    _save_reviews(rows)
    return card, ""


def approve(review_id: str, jobs_path: str | Path,
            now: float | None = None) -> tuple[dict | None, str]:
    """Apply the owner-approved instruction through the scheduler registry."""
    from . import scheduler
    now = time.time() if now is None else now
    rows = load_reviews()
    card = next((r for r in rows if r.get("id") == review_id), None)
    if card is None:
        return None, "unknown review"
    if card.get("status") != "pending":
        return None, f"review is already {card.get('status')}"
    suggested = str(card.get("suggested_text") or "").strip()[:MAX_TEXT]
    if not suggested:
        return None, "empty suggestion"
    jobs = scheduler.load_jobs(jobs_path)
    job = scheduler.get_job(jobs, str(card.get("job_id") or ""))
    if job is None:
        card["status"] = "rejected"
        card["reason"] = "job_missing"
        card["updated"] = now
        _save_reviews(rows)
        return card, "the scheduled job no longer exists"
    job["text"] = suggested
    job["reviewed_at"] = now
    try:
        scheduler.save_jobs(jobs_path, jobs)
    except OSError as e:
        return None, f"persist failed: {type(e).__name__}"
    card["status"] = "applied"
    card["updated"] = now
    _save_reviews(rows)
    return card, ""
