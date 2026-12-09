"""mycore.continuity — cross-terminal continuation (car B-4).

Design authority: docs/design/cross_terminal_continuity_design.md.

The product keeps ONE transcript per terminal (`web.jsonl` for the console,
`<chat_id>.jsonl` for a Telegram chat, `<route>:<sender>.jsonl` for a channel
route) because two writers over one file were never safe and a channel room
may hold somebody else's words. What was missing is the bridge: the owner
starts something at the desk and wants to finish it on the phone.

This module owns the rules of that bridge and NOTHING else:

  * which session ids are owner surfaces (`console`, `telegram`) and which
    are never offered (`channel` — the sender may not be the owner, `other`);
  * which rows may cross (D4): `user`/`assistant` text only, the last
    `TURN_ROWS` rows trimmed to start on a `user` row, `ROW_CHARS` per row,
    `TOTAL_CHARS` in total, and every row still VISIBLE under the forget
    ledger (D31);
  * `plan()` — read-only facts about one bridge (never writes a byte);
  * `apply()` — the ONE write: append the copied rows plus the announced
    receipt row to the destination transcript.

Wording lives in the locale packs (`cont.*`, `sess.*`): the module answers
FACTS (`turns`, `rows`, `chars`, `age_sec`, `preview`, `terminal`) and the
callers own the sentences. A copy is a COPY: the source file is opened for
reading only, and no function here can move or delete it (design D3).

English-only source (repo i18n policy).
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import session as sessmod

SESSION_SUFFIX = sessmod.SESSION_SUFFIX
ARCHIVE_DIR = "archive"

TURN_ROWS = 10                 # rows carried by one bridge
ROW_CHARS = 2000               # per-row hard cap
TOTAL_CHARS = 8000             # whole-bridge hard cap
MAX_CANDIDATES = 3             # rows the /continue list shows
PREVIEW_CHARS = 120            # "where it stopped" excerpt
TRUNC_MARK = " \u2026[truncated]"

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_WS_RE = re.compile(r"\s+")

CONSOLE = sessmod.TERMINAL_CONSOLE
TELEGRAM = sessmod.TERMINAL_TELEGRAM
CHANNEL = sessmod.TERMINAL_CHANNEL
OTHER = sessmod.TERMINAL_OTHER
OWNER_SURFACES = (CONSOLE, TELEGRAM)


# --------------------------------------------------------------- ids ------

def _base(sid: str) -> str:
    """The conversation stem without archive stamps — the SAME rule the
    session list uses (`session.session_base`), not a second copy of it."""
    return sessmod.session_base(sid)


def classify(sid: object) -> str:
    """`console` | `telegram` | `channel` | `other` — delegated to
    `mycore.session.terminal_of`, so the bridge and the session list can never
    disagree about what an id is (design D7)."""
    return sessmod.terminal_of(sid)


def short_id(sid: object) -> str:
    """The 4-character hint a chat row shows (`…3430`), so the owner can tell
    two Telegram chats apart without reading a full id."""
    base = _base(str(sid or ""))
    return base[-4:] if len(base) > 4 else base


def is_owner_surface(sid: object) -> bool:
    return classify(sid) in OWNER_SURFACES


def _same_family(sid: str, chat_key: str) -> bool:
    """Does `sid` belong to `chat_key` itself (or one of its topics)?"""
    base = _base(sid)
    key = _base(chat_key)
    return bool(key) and (base == key or base.startswith(key + ":"))


# ------------------------------------------------------- reading helpers --

def _enumerate(directory: str | Path, exclude: str) -> list[tuple[Path, str, int]]:
    """(path, sid, mtime) of every session file, newest first. A missing
    directory is an empty list — the list face never raises."""
    root = Path(directory)
    out: list[tuple[Path, str, int]] = []
    for folder, prefix in ((root, ""), (root / ARCHIVE_DIR, ARCHIVE_DIR + "/")):
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.suffix != SESSION_SUFFIX:
                continue
            try:
                if not p.is_file():
                    continue
                mtime = int(p.stat().st_mtime)
            except OSError:
                continue
            sid = prefix + p.stem
            if exclude and _same_family(sid, exclude):
                continue
            out.append((p, sid, mtime))
    out.sort(key=lambda row: row[2], reverse=True)
    return out


def _text_of(msg: object) -> str:
    if not isinstance(msg, dict):
        return ""
    if msg.get("role") not in ("user", "assistant"):
        return ""
    text = msg.get("content")
    return text if isinstance(text, str) else ""


def _load_visible(path: Path, directory: Path) -> tuple[list[dict], bool]:
    """(visible user/assistant rows, suppression_available)."""
    suppression = sessmod.message_suppression(directory)
    if not suppression.available:
        return [], False
    msgs = sessmod.Session(path).load()
    visible = sessmod.visible_session_messages(msgs, suppression)
    return [m for m in visible if _text_of(m).strip()], True


def _preview(text: str) -> str:
    flat = _WS_RE.sub(" ", _CTRL_RE.sub(" ", text or "")).strip()
    if len(flat) > PREVIEW_CHARS:
        flat = flat[:PREVIEW_CHARS].rstrip() + "\u2026"
    return flat


def age_parts(seconds: object) -> tuple[str, int]:
    """(unit, n) for the packs: `now` | `min` | `hour` | `day`.

    The caller renders `cont.age.<unit>`; `n` is the count for the three
    plural surfaces (never a fabricated zero)."""
    if isinstance(seconds, bool):
        sec = 0
    else:
        try:
            sec = max(0, int(float(seconds)))
        except (TypeError, ValueError):
            sec = 0
    if sec < 60:
        return "now", 0
    if sec < 3600:
        return "min", max(1, round(sec / 60))
    if sec < 86400:
        return "hour", max(1, round(sec / 3600))
    return "day", max(1, round(sec / 86400))


# ------------------------------------------------------------ candidates --

def candidates(directory: str | Path, *, exclude: str,
               limit: int = MAX_CANDIDATES, now: float | None = None,
               ) -> list[dict]:
    """Up to `limit` recent OWNER conversations that are not `exclude`,
    newest first. A session with nothing visible to carry is not offered.

    Row: {id, terminal, when, turns, preview}. `turns` counts the user rows
    ALREADY on disk (the honest "how much is there"), not what a bridge
    would carry — the bridge caps are `plan()`'s business."""
    root = Path(directory)
    want = max(1, min(int(limit or MAX_CANDIDATES), MAX_CANDIDATES))
    out: list[dict] = []
    for path, sid, mtime in _enumerate(root, exclude):
        if len(out) >= want:
            break
        if not is_owner_surface(sid):
            continue
        rows, available = _load_visible(path, root)
        if not available or not rows:
            continue
        out.append({"id": sid, "terminal": classify(sid), "when": mtime,
                    "turns": sum(1 for m in rows if m.get("role") == "user"),
                    "preview": _preview(_text_of(rows[-1]))})
    return out


# ---------------------------------------------------------------- bridge --

def _select(rows: list[dict], *, row_chars: int, total_chars: int) -> dict:
    """The cap pass: newest rows first, a row that would overflow the total
    ends the walk (so the copy is always a CONTIGUOUS tail), per-row text is
    truncated and marked, and the first row is trimmed to a `user` row so a
    dangling answer never starts the copy."""
    kept: list[dict] = []
    chars = 0
    total = max(200, int(total_chars or TOTAL_CHARS))
    per_row = max(80, int(row_chars or ROW_CHARS))
    truncated = 0
    for msg in reversed(rows):
        text = _text_of(msg)
        cut = text
        if len(cut) > per_row:
            cut = cut[:max(1, per_row - len(TRUNC_MARK))].rstrip() + TRUNC_MARK
            truncated += 1
        if kept and chars + len(cut) > total:
            break
        if not kept and len(cut) > total:
            cut = cut[:max(1, total - len(TRUNC_MARK))].rstrip() + TRUNC_MARK
            truncated += 1
        chars += len(cut)
        kept.append({"role": msg["role"], "content": cut,
                     **({"ts": msg["ts"]} if "ts" in msg else {})})
    kept.reverse()
    while kept and kept[0]["role"] != "user":
        chars -= len(kept[0]["content"])
        kept.pop(0)
    return {"messages": kept, "chars": chars, "truncated_rows": truncated}


def plan(directory: str | Path, source_sid: object, *,
         exclude: str = "", rows: int = TURN_ROWS, row_chars: int = ROW_CHARS,
         total_chars: int = TOTAL_CHARS, now: float | None = None) -> dict:
    """Read-only bridge facts. Never writes; never moves a source file.

    `ok: False` carries one machine reason the caller turns into a sentence:

        bad_id | not_found | same | channel | other | unavailable |
        nothing_to_carry
    """
    root = Path(directory)
    sid = str(source_sid or "").strip()
    terminal = classify(sid)
    base: dict = {"ok": False, "id": sid, "terminal": terminal,
                  "reason": ""}
    if exclude and sid and _same_family(sid, exclude):
        base["reason"] = "same"
        return base
    if terminal == CHANNEL:
        # A route key is never a source AND never a typo: say so without
        # pretending the session is missing (design D6).
        base["reason"] = CHANNEL
        return base
    owner = is_owner_surface(sid)
    try:
        # Resolve EVERY id: an unknown name is a missing conversation, not an
        # unsupported one — the sentence the owner gets must say which.
        path = sessmod.session_file(root, sid)
    except ValueError:
        base["reason"] = "bad_id"
        return base
    except FileNotFoundError:
        base["reason"] = "not_found"
        return base
    if not owner:
        base["reason"] = OTHER
        return base
    try:
        visible, available = _load_visible(path, root)
        mtime = int(path.stat().st_mtime)
    except OSError:
        base["reason"] = "unavailable"
        return base
    if not available:
        base["reason"] = "unavailable"
        return base
    picked = _select(visible[-max(1, int(rows or TURN_ROWS)):],
                     row_chars=row_chars, total_chars=total_chars)
    if not picked["messages"]:
        base["reason"] = "nothing_to_carry"
        return base
    last_ts = picked["messages"][-1].get("ts")
    when = last_ts if isinstance(last_ts, (int, float)) \
        and not isinstance(last_ts, bool) else mtime
    stamp = time.time() if now is None else float(now)
    return {
        "ok": True, "id": sid, "terminal": terminal, "reason": "",
        "messages": picked["messages"], "chars": picked["chars"],
        "rows": len(picked["messages"]),
        "truncated_rows": picked["truncated_rows"],
        "turns": sum(1 for m in picked["messages"] if m["role"] == "user"),
        "when": int(when), "age_sec": max(0, int(stamp - when)),
        "preview": _preview(picked["messages"][-1]["content"]),
    }


def apply(dest_path: str | Path, planned: dict, receipt_text: str, *,
          now: float | None = None) -> int:
    """Append the planned rows + the announced receipt to `dest_path`.

    The receipt is an ordinary `assistant` row (design D5): the transcript
    says what happened on every surface, and the model sees the seam. Returns
    how many rows were written (copied rows + receipt); raises OSError to the
    caller — nothing here swallows a failed write."""
    messages = list(planned.get("messages") or [])
    if not messages:
        return 0
    stamp = time.time() if now is None else float(now)
    receipt = (receipt_text or "").strip()
    out = [dict(m) for m in messages]
    if receipt:
        out.append({"role": "assistant", "content": receipt, "ts": stamp})
    sessmod.Session(dest_path).append_many(out)
    return len(out)
