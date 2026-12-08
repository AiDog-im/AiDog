"""mycore.chatbudget — per-chat spend attribution (car B-3, measurement half).

Design authority: docs/design/chat_budget_design.md section 2.

The 2026-11-27 pre-audit (section 5.5) recorded the finding this module
closes: the meter's rows carry `{ts, day, ep, model, ok, in, out, cached,
err}` and **no chat attribution at all**, so per-chat spend was not merely
unenforced — it was *unknown*. This module makes it a measured fact; the cap
that reads it lives in `mycore.leash.chat_gate`.

Contract:

  * ONE state file `<state>/chatbudget.json`, atomic write (tmp + replace):

        {"day": "2026-12-08",
         "chats": {"<16 hex>": {"in": n, "out": n, "calls": n}}}

  * Keys are HASHED — `hash_key(k)` = first 16 hex of sha256(k) — so the
    file can never leak a chat id, a group name or a topic title. The same
    zero-attribution rule the ledger follows.
  * UTC days (the same clock the global guardrails use — one clock, not
    two): a stored day that is not today reads as an empty map, and the
    next write rolls it over.
  * BOUNDED: at most `MAX_CHATS` keys (least-recently-used dropped, one
    `CHATBUDGET_DROP reason=lru` line per write that dropped anything) and
    a file larger than `MAX_FILE_BYTES` is reset, never read.
  * NEVER BREAKS A CALL: every write is wrapped — a read-only state dir
    degrades to a dropped row, never a chat failure (`record` returns False).
  * `used()` answers `available: False` for an absent/unreadable file — never
    a fabricated 0 that reads as "spent nothing" (the doctrine the meter
    already follows: unknown never dresses up as OK).

Honest limits (repeated by the UI): the counter is per instance (a
multi-profile install counts each profile separately), per profile state
dir, and it counts what the provider REPORTED — a provider that omits usage
gives no count (the call is still counted; the tokens are not guessed).
Concurrent writers in two processes (console + service) share the file; an
atomic replace prevents a torn read, and a lost update can only under-count.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (profile path seam)

STATE_FILE_NAME = "chatbudget.json"
MAX_CHATS = 64                 # least-recently-used beyond this
MAX_FILE_BYTES = 256 * 1024    # larger = reset, never read
MAX_KEY_CHARS = 96             # a chat key is one bounded single-line token

_lock = threading.Lock()
_log_writer: Callable[..., None] | None = None


def state_path() -> Path:
    return pp.state_dir(REPO) / STATE_FILE_NAME


def set_logger(writer: Callable[..., None] | None) -> None:
    """Service log seam (ServiceLog.write-shaped). Absent = silent — the
    module stays import-free of the service layer."""
    global _log_writer
    _log_writer = writer


def _log(event: str, *fields: str) -> None:
    fn = _log_writer
    if fn is None:
        return
    try:
        fn(event, *fields)
    except Exception:  # noqa: BLE001 — logging must never break accounting
        pass


# ------------------------------------------------------------------ keys ---

def hash_key(chat_key: str) -> str:
    """Stable, non-reversible 16-hex key. Not a security boundary on its own
    (a numeric chat id is guessable by brute force) — it is the zero-echo
    rule: the file itself never carries the id."""
    return hashlib.sha256(str(chat_key).encode("utf-8")).hexdigest()[:16]


def _clean_key(chat_key: object) -> str | None:
    if not isinstance(chat_key, str):
        return None
    key = chat_key.strip()
    if not key or len(key) > MAX_KEY_CHARS:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in key):
        return None
    return key


def _count(val: object) -> int | None:
    """A reported token count: non-negative int, bool refused, None = absent
    (honest silence, never a fabricated 0)."""
    if val is None:
        return 0
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        return None
    return val


# ----------------------------------------------------------------- state ---

def _today(now: float | None = None) -> str:
    return datetime.fromtimestamp(
        time.time() if now is None else float(now), timezone.utc).strftime(
            "%Y-%m-%d")


def _read_today(now: float | None = None) -> tuple[dict, str]:
    """(today's map, status) with status in {"ok", "absent", "reset"}.

    "ok" = a readable file (a stale day name is honestly an empty today);
    "absent" = no file yet; "reset" = corrupt/oversized/wrong shape — the
    next `record` rewrites it, `used` reports unavailable meanwhile."""
    path = state_path()
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return {}, "absent"
    except OSError:
        return {}, "reset"
    if size > MAX_FILE_BYTES:
        _log("CHATBUDGET_RESET", "reason=oversized", f"bytes={size}")
        return {}, "reset"
    try:
        raw = path.read_text(encoding="utf-8")
        doc = json.loads(raw)
    except (OSError, ValueError):
        _log("CHATBUDGET_RESET", "reason=corrupt")
        return {}, "reset"
    if not isinstance(doc, dict) or not isinstance(doc.get("chats"), dict):
        _log("CHATBUDGET_RESET", "reason=shape")
        return {}, "reset"
    if str(doc.get("day") or "") != _today(now):
        return {}, "ok"               # day rolled over: today really is 0
    chats = {}
    for key, row in doc["chats"].items():
        if not isinstance(key, str) or not isinstance(row, dict):
            continue
        chats[key] = {"in": max(0, _count(row.get("in")) or 0),
                      "out": max(0, _count(row.get("out")) or 0),
                      "calls": max(0, _count(row.get("calls")) or 0)}
    return chats, "ok"


def _write(chats: dict, now: float | None = None) -> bool:
    path = state_path()
    doc = {"day": _today(now), "chats": chats}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False,
                                  separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def record(chat_key: object, in_tok: object = None,
           out_tok: object = None) -> bool:
    """Add one attempt to `chat_key`'s UTC-day row. Bad key / bad numbers are
    refused (return False); a write failure is a dropped row, never a raise."""
    key = _clean_key(chat_key)
    if key is None:
        return False
    it = _count(in_tok)
    ot = _count(out_tok)
    if it is None or ot is None:
        return False
    dropped = 0
    with _lock:
        chats, _status = _read_today()
        h = hash_key(key)
        row = chats.pop(h, None) or {}
        row = {"in": int(row.get("in") or 0) + it,
               "out": int(row.get("out") or 0) + ot,
               "calls": int(row.get("calls") or 0) + 1}
        chats[h] = row                  # re-insert = most recently used
        while len(chats) > MAX_CHATS:
            chats.pop(next(iter(chats)))
            dropped += 1
        ok = _write(chats)
    if dropped:
        _log("CHATBUDGET_DROP", "reason=lru", f"count={dropped}")
    return ok


def used(chat_key: object, now: float | None = None) -> dict:
    """Today's row for `chat_key`: {tokens, calls, available[, reason, hashed]}.
    An absent/unreadable store answers available=False with tokens 0."""
    key = _clean_key(chat_key)
    h = hash_key(key) if key is not None else ""
    with _lock:
        chats, status = _read_today(now)
    if status != "ok":
        return {"tokens": 0, "calls": 0, "available": False,
                "reason": status, "hashed": h}
    row = chats.get(h) or {}
    return {"tokens": int(row.get("in") or 0) + int(row.get("out") or 0),
            "in": int(row.get("in") or 0),
            "out": int(row.get("out") or 0),
            "calls": int(row.get("calls") or 0),
            "available": True, "hashed": h}


def rows(now: float | None = None) -> dict:
    """The console table's read model: every chat held today, busiest first.

    Rows carry the HASH only (never a chat id); the console maps the hash
    back to a name it already displays (session list / scheduler jobs), so a
    row can only ever be labelled by an object the owner can see."""
    with _lock:
        chats, status = _read_today(now)
    out = [{"hashed": h,
            "in": int(row.get("in") or 0),
            "out": int(row.get("out") or 0),
            "tokens": int(row.get("in") or 0) + int(row.get("out") or 0),
            "calls": int(row.get("calls") or 0)}
           for h, row in chats.items()]
    out.sort(key=lambda r: (-r["tokens"], -r["calls"], r["hashed"]))
    return {"available": status == "ok", "day": "utc",
            "reason": "" if status == "ok" else status,
            "count": len(out), "rows": out}


def reset(now: float | None = None) -> None:
    """Test/support seam: write an empty today (never called by the gate)."""
    with _lock:
        _write({}, now)
