"""mycore.jobsuggest — conversation-driven schedule suggestion cards (P2-5).

A message that asks for a reminder / due date / price alert is recognized
deterministically and turned into a SUGGESTION CARD. Nothing is scheduled
until the owner approves the card (console /api/job-suggestions, Bearer);
dismissing it does nothing. The model may still create a cron itself through
the existing `cron` tool — when it did, the service skips the suggestion.

Contracts:
  * heuristic, offline, deterministic; no model call;
  * text parsing yields one concrete `scheduler` spec (once/daily), validated
    through `scheduler.parse_spec` before the card is stored;
  * card store bounded (<state>/job_suggestions.json), redacted preview;
  * approve is the ONLY path that creates a job, and it re-validates the spec.

English comments per repo i18n policy (Chinese patterns are \\u-escaped).
"""
from __future__ import annotations

import json
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402
from .redact import mask_secrets

STATE_FILE = "job_suggestions.json"
MAX_PENDING = 32
MAX_KEEP = 64
BJ_TZ = timezone(timedelta(hours=8))

_INTENT_RE = re.compile(
    r"(?i)(?:\bremind me\b|\breminder\b|\bnotify me\b|\balert me\b|"
    r"\bprice alert\b|\bdue date\b|\bschedule (?:a |an )?\w+|"
    r"\bevery day\b|\bdaily at\b)|"
    r"[\u63d0\u9192\u63d0\u9192\u6211|\u5230\u671f|\u4ef7\u683c\u63d0\u9192|"
    r"\u6bcf\u5929|\u5b9a\u65f6]")
_TIME24 = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)")
_AT_HOUR = re.compile(r"(?i)\b(?:at|@)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b")
_IN_N = re.compile(r"(?i)\bin\s+(\d{1,3})\s*(min(?:ute)?s?|m|h(?:ours?|rs?)?)\b")
_EVERY_N = re.compile(r"(?i)\b(?:every|each)\s+(\d{1,3})\s*"
                      r"(min(?:ute)?s?|m|h(?:ours?|rs?)?)\b")
_TOMORROW = re.compile(r"(?i)\b(tomorrow|tmr)\b|[\u660e\u5929]")
_TODAY = re.compile(r"(?i)\btoday\b|[\u4eca\u5929]")
_NEXT_WEEK = re.compile(r"(?i)\bnext\s+(monday|tuesday|wednesday|thursday|"
                        r"friday|saturday|sunday)\b")


def _path() -> Path:
    return pp.state_dir(pp.REPO) / STATE_FILE


def load_cards() -> list[dict]:
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
        return [c for c in doc if isinstance(c, dict) and c.get("id")] \
            if isinstance(doc, list) else []
    except (OSError, ValueError):
        return []


def _save(cards: list[dict]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = [c for c in cards if c.get("status") == "pending"]
    done = [c for c in cards if c.get("status") != "pending"]
    path.write_text(json.dumps((pending + done)[:MAX_KEEP],
                               ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _redact(text: str, limit: int = 160) -> str:
    masked, _ = mask_secrets(" ".join(str(text or "").split()))
    return masked[:limit]


def parse_intent(text: str, now: float | None = None) -> dict | None:
    """-> {spec, kind, confidence, reason} or None when no schedule intent."""
    raw = str(text or "").strip()
    if not raw or len(raw) > 2000:
        return None
    if not _INTENT_RE.search(raw):
        return None
    now = time.time() if now is None else float(now)
    local = datetime.fromtimestamp(now, BJ_TZ)
    spec = ""
    # interval: every N minutes/hours
    m = _EVERY_N.search(raw)
    if m:
        n = int(m.group(1))
        unit = m.group(2).lower()
        minutes = n * 60 if unit.startswith("h") else n
        minutes = max(1, min(525600, minutes))
        if minutes % 60 == 0 and minutes <= 24 * 60 * 60:
            spec = f"every {minutes // 60}h"
        else:
            spec = f"every {minutes}m"
    if not spec:
        # "in N minutes/hours" -> one-shot at computed local time
        m = _IN_N.search(raw)
        if m:
            n = int(m.group(1))
            unit = m.group(2).lower()
            delta = n * 3600 if unit.startswith("h") else n * 60
            target = datetime.fromtimestamp(now + max(60, delta), BJ_TZ)
            spec = f"once {target.strftime('%Y-%m-%d %H:%M')}"
    if not spec:
        hour = minute = None
        m = _TIME24.search(raw)
        if m:
            hour, minute = int(m.group(1)), int(m.group(2))
        else:
            m = _AT_HOUR.search(raw)
            if m:
                hour = int(m.group(1))
                minute = int(m.group(2) or 0)
                ampm = (m.group(3) or "").lower()
                if ampm == "pm" and hour < 12:
                    hour += 12
                if ampm == "am" and hour == 12:
                    hour = 0
        if hour is not None and 0 <= hour <= 23 and 0 <= minute <= 59:
            daily = re.search(r"(?i)\b(?:every day|daily|each day)\b|"
                              r"[\u6bcf\u5929]", raw)
            if daily:
                spec = f"daily {hour:02d}:{minute:02d}"
            else:
                target = local.replace(hour=hour, minute=minute, second=0,
                                       microsecond=0)
                if _TOMORROW.search(raw) or target <= local:
                    if _TOMORROW.search(raw) or not _TODAY.search(raw):
                        target = target + timedelta(days=1)
                spec = f"once {target.strftime('%Y-%m-%d %H:%M')}"
    if not spec:
        return None
    try:
        fields = __import__("mycore.scheduler", fromlist=["parse_spec"]).parse_spec(spec)
    except Exception:  # noqa: BLE001
        return None
    kind = "prompt" if ("price" in raw.lower() or "\u4ef7\u683c" in raw) \
        else "message"
    return {"spec": spec, "kind": kind, "fields": fields,
            "confidence": 0.8, "reason": "schedule intent detected"}


def propose(text: str, chat_key: str = "", origin=None,
            now: float | None = None) -> dict | None:
    """Create (or return existing pending) suggestion card for `text`."""
    parsed = parse_intent(text, now=now)
    if not parsed:
        return None
    now = time.time() if now is None else float(now)
    cards = load_cards()
    preview = _redact(text, 160)
    for card in cards:
        if card.get("status") == "pending" \
                and card.get("chat_key") == str(chat_key) \
                and card.get("text_preview") == preview:
            return card
    job_text = re.sub(r"(?i)^\s*(?:remind me(?: to| that)?|reminder:?)\s*",
                      "", str(text or "").strip()).strip() or str(text).strip()
    job_text = _redact(job_text, 400)
    card = {"id": f"js_{int(now)}-{secrets.token_hex(4)}",
            "chat_key": str(chat_key)[:120],
            "origin": origin if isinstance(origin, (int, str)) else None,
            "text_preview": preview, "job_text": job_text,
            "spec": parsed["spec"], "kind": parsed["kind"],
            "name": preview[:40], "created": now, "status": "pending"}
    pending_n = sum(1 for c in cards if c.get("status") == "pending")
    if pending_n >= MAX_PENDING:
        return None
    _save([card] + cards)
    return card


def get_card(card_id: str) -> dict | None:
    return next((c for c in load_cards() if c.get("id") == card_id), None)


def dismiss(card_id: str, now: float | None = None) -> tuple[dict | None, str]:
    cards = load_cards()
    card = next((c for c in cards if c.get("id") == card_id), None)
    if card is None:
        return None, "unknown suggestion"
    if card.get("status") != "pending":
        return None, f"suggestion is already {card.get('status')}"
    card["status"] = "dismissed"
    card["updated"] = time.time() if now is None else float(now)
    _save(cards)
    return card, ""


def approve(card_id: str, jobs_path: str | Path,
            now: float | None = None) -> tuple[dict | None, str]:
    """Owner-approved: create the cron job through the scheduler module."""
    from . import scheduler
    now = time.time() if now is None else float(now)
    cards = load_cards()
    card = next((c for c in cards if c.get("id") == card_id), None)
    if card is None:
        return None, "unknown suggestion"
    if card.get("status") != "pending":
        return None, f"suggestion is already {card.get('status')}"
    jobs = scheduler.load_jobs(jobs_path)
    try:
        job = scheduler.create_job(
            jobs, str(card.get("spec") or ""), str(card.get("job_text") or ""),
            kind=str(card.get("kind") or "message"),
            source="command", origin=card.get("origin"),
            now=now, name=str(card.get("name") or "")[:40] or None)
        scheduler.save_jobs(jobs_path, jobs)
    except scheduler.SpecError as e:
        card["status"] = "rejected"
        card["reason"] = str(e)[:160]
        card["updated"] = now
        _save(cards)
        return card, str(e)
    except OSError as e:
        return None, f"persist failed: {type(e).__name__}"
    card["status"] = "approved"
    card["job_id"] = job["id"]
    card["updated"] = now
    _save(cards)
    return card, ""


def list_cards(limit: int = 40) -> list[dict]:
    return load_cards()[:max(1, int(limit))]
