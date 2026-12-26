"""mycore.ratelimit — provider usage-limit continuation (P2-1).

When a model call fails with a rate / usage limit (HTTP 429 or a usage-limit
message), this module parses the reset window, keeps the partial reply that
was already streamed, and schedules ONE continuation that resumes the same
task without re-running tools that already completed.

Contracts:
  * parse-only: `parse_limit(error_text, headers, now)` returns a bounded
    wait in seconds (retry-after header, "retry in N", "try again in 2m", an
    ISO/epoch timestamp, or provider reset headers). Default backoff is
    conservative and capped; a provider hint can shorten or lengthen it only
    inside `MIN_WAIT..MAX_WAIT`.
  * one active continuation per chat key; cancelling is immediate; switching
    provider simply changes the chat key (the continuation belongs to the
    caller, the caller picks the model on retry).
  * no tool is re-executed: the continuation resumes from the SAME message
    list in memory (the loop appends the tool results already done).

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402

MIN_WAIT = 5.0
MAX_WAIT = 3600.0
DEFAULT_WAIT = 30.0
MAX_PENDING = 64
_LIMIT_RE = re.compile(r"(?i)(?:rate[ _-]?limit|usage[ _-]?limit|too many "
                       r"requests|quota exceeded|limit reached|rate_limit)")
_RETRY_IN_RE = re.compile(r"(?i)(?:retry|try again|wait)(?:[\s_-]*(?:after|in))?"
                          r"\s*[=:]?\s*"
                          r"(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds|m|min|mins|"
                          r"minutes|h|hour|hours)?")
_RETRY_AFTER_MS_RE = re.compile(r"(?i)retry-after-ms\s*[=:]\s*(\d+)")
_RETRY_AFTER_RE = re.compile(r"(?i)retry-after\s*[=:]\s*(\d+(?:\.\d+)?)\s*"
                             r"(ms|s|m|h)?")
_ISO_RE = re.compile(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?"
                     r"(?:Z|[+-]\d{2}:?\d{2})?)")


def _store_path() -> Path:
    return pp.state_dir(pp.REPO) / "ratelimit.json"


def load_pending() -> list[dict]:
    try:
        doc = json.loads(_store_path().read_text(encoding="utf-8"))
        return [p for p in doc if isinstance(p, dict) and p.get("key")] \
            if isinstance(doc, list) else []
    except (OSError, ValueError):
        return []


def _save(rows: list[dict]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows[:MAX_PENDING], ensure_ascii=True, indent=1),
                    encoding="utf-8")


def is_limit_error(error_text: object) -> bool:
    text = str(error_text or "")
    return bool(_LIMIT_RE.search(text)) or " HTTP 429" in (" " + text)


def parse_limit(error_text: object = "", headers: dict | None = None,
                now: float | None = None) -> dict:
    """Parse one usage-limit failure -> {wait_sec, until, source}."""
    now = time.time() if now is None else float(now)
    text = str(error_text or "")
    hdrs = {str(k).lower(): str(v) for k, v in (headers or {}).items()
            if v is not None}
    sources = {
        "retry-after-ms": hdrs.get("retry-after-ms"),
        "retry-after": hdrs.get("retry-after"),
        "x-ratelimit-reset-requests": hdrs.get("x-ratelimit-reset-requests"),
        "x-ratelimit-reset-tokens": hdrs.get("x-ratelimit-reset-tokens"),
        "x-ratelimit-reset": hdrs.get("x-ratelimit-reset"),
        "x-ratelimit-reset-at": hdrs.get("x-ratelimit-reset-at"),
        "anthropic-ratelimit-requests-reset":
            hdrs.get("anthropic-ratelimit-requests-reset"),
    }
    candidates: list[tuple[float, str]] = []
    for name, value in sources.items():
        if not value:
            continue
        raw = value.strip()
        if name == "retry-after-ms":
            try:
                candidates.append((float(raw) / 1000.0, name))
            except ValueError:
                pass
            continue
        if name == "retry-after":
            try:
                candidates.append((float(raw), name))
                continue
            except ValueError:
                pass
        wait = _parse_duration(raw)
        if wait is not None:
            candidates.append((wait, name))
            continue
        ts = _parse_timestamp(raw)
        if ts is not None:
            candidates.append((max(0.0, ts - now), name))
    m = _RETRY_AFTER_MS_RE.search(text)
    if m:
        candidates.append((float(m.group(1)) / 1000.0, "retry-after-ms"))
    m = _RETRY_AFTER_RE.search(text)
    if m:
        val = _parse_duration(m.group(1) + (m.group(2) or "s"))
        if val is not None:
            candidates.append((val, "retry-after"))
    for m in _RETRY_IN_RE.finditer(text):
        wait = _parse_duration(m.group(1) + (m.group(2) or "s"))
        if wait is not None:
            candidates.append((wait, "message"))
    for m in _ISO_RE.finditer(text):
        ts = _parse_timestamp(m.group(1))
        if ts is not None:
            candidates.append((max(0.0, ts - now), "message-iso"))
    wait = DEFAULT_WAIT
    source = "default"
    if candidates:
        # Prefer headers over prose; among equals take the LARGEST wait so a
        # hint never makes us hammer the provider earlier than it asked.
        header_hits = [(w, s) for w, s in candidates if s != "message"
                       and s != "message-iso"]
        pool = header_hits or candidates
        wait, source = max(pool, key=lambda item: item[0])
    clamped = max(MIN_WAIT, min(MAX_WAIT, float(wait)))
    return {"wait_sec": clamped, "until": now + clamped, "source": source,
            "raw_wait": float(wait)}


def _parse_duration(raw: str) -> float | None:
    text = str(raw or "").strip().lower()
    if not text:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(ms|s|sec|secs|seconds|m|min|mins|"
                     r"minutes|h|hour|hours)?", text)
    if not m:
        # composite OpenAI style "1h2m3s" or "6m0s"
        total = 0.0
        found = False
        for num, unit in re.findall(
                r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", text):
            found = True
            total += _unit(float(num), unit)
        return total if found else None
    return _unit(float(m.group(1)), m.group(2) or "s")


def _unit(value: float, unit: str) -> float:
    if unit == "ms":
        return value / 1000.0
    if unit.startswith("m"):
        return value * 60.0
    if unit.startswith("h"):
        return value * 3600.0
    return value


def _parse_timestamp(raw: str) -> float | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        val = float(text)
    except ValueError:
        val = None
    if val is not None:
        # Epoch: milliseconds vs seconds.
        if val > 10_000_000_000:
            return val / 1000.0
        return val
    try:
        from datetime import datetime, timezone
        norm = text.replace("Z", "+00:00")
        doc = datetime.fromisoformat(norm)
        if doc.tzinfo is None:
            doc = doc.replace(tzinfo=timezone.utc)
        return doc.timestamp()
    except ValueError:
        return None


def schedule(key: str, wait_sec: float, partial_text: str = "",
             now: float | None = None) -> dict:
    """Record ONE pending continuation for `key` (deduped by key)."""
    now = time.time() if now is None else float(now)
    wait = max(MIN_WAIT, min(MAX_WAIT, float(wait_sec)))
    rows = [r for r in load_pending() if r.get("key") != key]
    partial = str(partial_text or "")
    # P2-1: keep the partial reply text (redacted, bounded) so the
    # continuation can show/continue it without re-running anything; the
    # store is 0600 under the profile state root.
    try:
        from .redact import mask_secrets
        partial = mask_secrets(partial)[0]
    except Exception:  # noqa: BLE001
        partial = ""
    partial = partial[:4000]
    row = {"key": str(key)[:120], "due": now + wait,
           "wait_sec": wait, "partial_chars": len(partial),
           "partial": partial, "created": now, "cancelled": False}
    _save([row] + rows)
    path = _store_path()
    try:
        import os
        os.chmod(path, 0o600)
    except OSError:
        pass
    return row


def pending_for(key: str, now: float | None = None) -> dict | None:
    now = time.time() if now is None else float(now)
    row = next((r for r in load_pending()
                if r.get("key") == key and not r.get("cancelled")), None)
    if row is None:
        return None
    row = dict(row)
    row["due_in"] = max(0.0, float(row.get("due") or now) - now)
    row["due_now"] = row["due_in"] <= 0
    return row


def cancel(key: str) -> bool:
    rows = load_pending()
    changed = False
    for row in rows:
        if row.get("key") == key and not row.get("cancelled"):
            row["cancelled"] = True
            changed = True
    if changed:
        _save(rows)
    return changed


def clear(key: str) -> bool:
    rows = load_pending()
    keep = [r for r in rows if r.get("key") != key]
    if len(keep) != len(rows):
        _save(keep)
        return True
    return False
