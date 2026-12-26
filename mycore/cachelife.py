"""mycore.cachelife — prompt-cache lifecycle awareness (P2-2).

We do not send provider cache directives ourselves; what we CAN do is learn
from the provider-reported cache counts (`usage.cached_tokens`) and report an
honest lifecycle state:

    cold      no successful call recorded yet
    warm      a cached call happened and its TTL is still open
    stale     TTL nearly elapsed (<= 20% left) — next call will rebuild
    expired   TTL elapsed while idle — a new prefix will be paid once
    unknown   the provider reports no cache counts (absence, never 0)

The state feeds two things: (a) a console status object with the hit rate
and an estimated token saving = cached_tokens (provider-reported only), and
(b) a compaction hint: when a warm cache is about to expire and the payload
is already large, prepare/fold EARLY so the rebuilt prefix is paid once.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402

DEFAULTS = {"enabled": True, "ttl_sec": 300, "early_ratio": 0.6}
MAX_HISTORY = 40
STALE_RATIO = 0.8


def settings() -> dict:
    out = dict(DEFAULTS)
    try:
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        blk = (doc.get("mycore") or {}).get("cache_life") \
            if isinstance(doc, dict) else None
        if isinstance(blk, dict):
            if isinstance(blk.get("enabled"), bool):
                out["enabled"] = blk["enabled"]
            if isinstance(blk.get("ttl_sec"), int) and not isinstance(
                    blk.get("ttl_sec"), bool) and 30 <= blk["ttl_sec"] <= 3600:
                out["ttl_sec"] = blk["ttl_sec"]
            if isinstance(blk.get("early_ratio"), (int, float)) \
                    and not isinstance(blk.get("early_ratio"), bool) \
                    and 0.2 <= blk["early_ratio"] <= 0.95:
                out["early_ratio"] = float(blk["early_ratio"])
    except Exception:  # noqa: BLE001
        pass
    return out


def state_path() -> Path:
    return pp.state_dir(pp.REPO) / "cache_life.json"


def _load() -> dict:
    try:
        doc = json.loads(state_path().read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save(doc: dict) -> None:
    try:
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=True, indent=1),
                        encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def note_call(model: str = "", in_tokens: int | None = None,
              cached_tokens: int | None = None,
              now: float | None = None) -> dict:
    """Record one completed call's provider-reported cache numbers."""
    now = time.time() if now is None else float(now)
    doc = _load()
    history = doc.get("history") if isinstance(doc.get("history"), list) else []
    reported = isinstance(cached_tokens, int)
    row = {"ts": now, "model": str(model or "")[:80],
           "in": in_tokens if isinstance(in_tokens, int) else None,
           "cached": cached_tokens if reported else None}
    history.append(row)
    doc["history"] = history[-MAX_HISTORY:]
    doc["last_call_at"] = now
    doc["last_model"] = row["model"]
    doc["last_in"] = row["in"]
    doc["last_cached"] = row["cached"]
    doc["reported"] = bool(doc.get("reported")) or reported
    _save(doc)
    return doc


def status(now: float | None = None) -> dict:
    """Honest cache lifecycle + saved-token estimate (no fabricated 0)."""
    now = time.time() if now is None else float(now)
    cfg = settings()
    doc = _load()
    history = [r for r in (doc.get("history") or []) if isinstance(r, dict)]
    last = history[-1] if history else None
    ttl = int(cfg["ttl_sec"])
    out = {"available": bool(cfg["enabled"]), "ttl_sec": ttl,
           "state": "cold", "age_sec": None, "expires_in": None,
           "last_call": None, "hit_rate": None, "cached_tokens": None,
           "in_tokens": None, "estimated_saved_tokens": None,
           "calls": len(history), "reported_calls": 0,
           "compaction_hint": {"recommend": False, "reason": "cold"}}
    if not history or last is None:
        return out
    if not cfg["enabled"]:
        out["state"] = "unknown"
        out["compaction_hint"]["reason"] = "disabled"
        return out
    reported = [r for r in history if isinstance(r.get("cached"), int)]
    out["reported_calls"] = len(reported)
    out["last_call"] = {"ts": last.get("ts"), "model": last.get("model"),
                        "in": last.get("in"), "cached": last.get("cached")}
    if reported:
        total_in = sum(int(r["in"]) for r in reported
                       if isinstance(r.get("in"), int))
        total_cached = sum(int(r["cached"]) for r in reported)
        out["cached_tokens"] = total_cached
        out["in_tokens"] = total_in
        out["estimated_saved_tokens"] = total_cached
        if total_in > 0:
            out["hit_rate"] = round(total_cached / total_in, 4)
    else:
        out["state"] = "unknown"
    age = max(0.0, now - float(last.get("ts") or now))
    out["age_sec"] = round(age, 1)
    remaining = max(0.0, ttl - age)
    out["expires_in"] = round(remaining, 1)
    if out["state"] != "unknown":
        last_cached = last.get("cached")
        if not isinstance(last_cached, int):
            out["state"] = "unknown"
        elif last_cached <= 0:
            out["state"] = "cold"
        elif age >= ttl:
            out["state"] = "expired"
        elif age >= ttl * STALE_RATIO:
            out["state"] = "stale"
        else:
            out["state"] = "warm"
    reason = out["state"]
    out["compaction_hint"] = {
        "recommend": out["state"] in ("stale", "expired"),
        "reason": reason,
        "detail": ("prompt cache is about to expire — compact/prepare ahead so "
                   "the rebuilt prefix is paid once")
        if out["state"] in ("stale", "expired") else ""}
    return out


def preflight_hint(used_chars: int, budget_chars: int | None,
                   now: float | None = None) -> dict:
    """Should the loop prepare its fold early because the cache is old?"""
    cfg = settings()
    if not cfg["enabled"] or not budget_chars or budget_chars <= 0:
        return {"recommend": False, "reason": "disabled"}
    st = status(now)
    if st["state"] not in ("stale", "expired"):
        return {"recommend": False, "reason": st["state"]}
    if used_chars < int(budget_chars * float(cfg["early_ratio"])):
        return {"recommend": False, "reason": "below_early_ratio"}
    return {"recommend": True, "reason": st["state"],
            "used_ratio": round(used_chars / budget_chars, 3)}
