"""mycore.checkin — the daily small-talk lane's decision and its prompt.

Design authority: docs/design/proactive_service_design.md §3.5 (car P-C).

This is the ONLY proactive lane that spends model tokens, which is exactly
why it ships off and why this module holds NO client and NO transport: the
model call lives in `mycore.service._maybe_checkin` (the same AST-asserted
absence `mycore.proactive` keeps). Everything here is a pure function of its
arguments — `due()` answers "may the leg run its one turn now?", and the
three reply helpers police the answer:

  due()          the one gate: opt-in, once per Beijing day, never inside a
                 quiet window, never inside 24 h of the last proactive
                 message, never while a turn is in flight, and never past
                 the observation budget (`mycore.proactive.check`).
  build_prompt() one prompt from the three bounded sources, in priority
                 order: the owner's allowed interests, today's undelivered
                 observations, the tail of the last conversation.
  is_nothing()   the honest skip: a NOTHING answer sends NOTHING.
  clip()         the hard 300-character bound, applied before the gate.

Contracts (asserted by mycore/tests/run.py `checkin:` lane):

* ONE TURN A DAY. `checkin_at` is a wall-clock point on the Beijing day and
  `checkin_day` records the day the lane last ran, so a poll loop that
  re-checks every minute cannot run it twice.
* THE PROMPT CARRIES NO SECRET AND NO MACHINE DETAIL. Every fragment is
  masked (credential shapes), path-scrubbed and id-scrubbed before it is
  composed; the module's own skeleton names no path, no chat id and no
  credential. A leak here would reach a third-party model. Honest limit: the
  masker is shape-based (`mycore.redact`), so an arbitrary passphrase with
  no credential shape is not detectable — the mode is opt-in for that
  reason, and the sources are the owner's own interests, own findings and
  own transcript tail.
* THE LANE MAY REFUSE TO SPEAK. "If there is nothing worth saying, answer
  NOTHING" is written into the prompt and a NOTHING reply is a success, not
  a failure — the dog never invents work to look busy.

English-only source (repo i18n policy); the reply language follows the
service's own language, passed in as a name.
"""
from __future__ import annotations

import re
import unicodedata

from . import proactive
from . import redact

DAY_SECONDS = 86400
BEIJING_OFFSET = proactive.BEIJING_OFFSET     # fixed +08:00 (one clock)
GAP_SEC = DAY_SECONDS                         # 24 h since the last proactive message
REPLY_CAP = 300                               # hard character bound on the reply
PROMPT_TAIL_CAP = 600                         # bounded conversation excerpt
PROMPT_FINDING_CAP = 5                        # observations named in the prompt
PROMPT_TAG_CAP = 8                            # interests named in the prompt
PROMPT_LINE_CAP = 160                         # one prompt line
DEFAULT_LANG_NAME = "English"

# Path shapes are scrubbed OUT of the prompt: a fragment read from a session
# tail may legitimately contain one, and a path is machine detail a
# third-party model has no business reading. Deliberately narrow — a token
# with no separator is left alone.
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"']*|~[/\\][^\s\"']*|/(?:[\w.@%+-]+/)+[\w.@%+-]*)")
# Long digit runs are chat ids / phone-shaped ids: never prompt material.
_ID_RE = re.compile(r"\b\d{6,}\b")
_NOTHING_EDGES = " \t\r\n.,;:!?\"'`*_~-()[]{}<>"\
    "\u3002\uff0c\u3001\uff1b\uff1a\uff01\uff1f\uff08\uff09\u300c\u300d"


# ------------------------------------------------------------- the clock ---
def at_epoch(cfg: dict, now: float) -> float:
    """Today's `checkin_at` as an epoch on the Beijing clock (0.0 = unset).

    The one parser: `mycore.proactive` owns the HH:MM grammar, so a value
    that reaches here has already been validated; a hand-built dict gets the
    tolerant read (unusable -> 0.0 -> the lane stays off)."""
    point = str((cfg or {}).get("checkin_at") or "")
    if not point:
        return 0.0
    parts = point.split(":")
    if len(parts) != 2 or len(parts[0]) != 2 or len(parts[1]) != 2 \
            or not all(p.isdigit() for p in parts):
        return 0.0                       # unusable shape: the lane stays off
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return 0.0
    day_start = float(now) - (float(now) + BEIJING_OFFSET) % DAY_SECONDS
    return day_start + hour * 3600 + minute * 60


def quiet_now(cfg: dict, now: float, lane_windows=()) -> bool:
    """Union of the global window and any lane window handed in.

    The check-in lane owns no window of its own (`checkin_at` already places
    it), so the union is exactly the global one today — the parameter exists
    so a future lane-specific window cannot grow a second parser."""
    windows = [str((cfg or {}).get("quiet_hours") or "")]
    windows += [str(w or "") for w in (lane_windows or ())]
    return any(proactive.is_quiet(w, now) for w in windows if w)


def due(cfg: dict, state: dict, now: float, *, in_flight: bool = False,
        lane_windows=()) -> dict:
    """May the check-in leg run its one turn now?

    Returns {"ok", "reason", "at", "gate"}: `reason` is "" only when ok is
    true, else one of

      "off"        the master switch is off, or chatty mode has no time set
                   (the shipped default: this lane never runs unprompted)
      "mode"       `mode` is not "chatty" (the digest/observation lane)
      "done"       this Beijing day already got its check-in
      "quiet"      the global window (unioned with any lane window)
      "in_flight"  a turn is live — one turn at a time, always
      "early"      before today's point, or inside 24 h of the last
                   proactive message (any lane)
      "cap"        the observation budget refuses (decay / cap / interval);
                   `gate` carries the underlying `proactive` reason

    `at` is today's point as an epoch (0.0 when unset), so a caller can say
    "in Nm" without a second HH:MM parser."""
    now = float(now)
    cfg = cfg or {}
    state = state or {}
    out = {"ok": False, "reason": "", "at": at_epoch(cfg, now), "gate": ""}

    if not cfg.get("enabled"):
        out["reason"] = "off"
        return out
    if cfg.get("mode") != "chatty":
        out["reason"] = "mode"
        return out
    if not out["at"]:
        # A chatty mode with no time has nowhere to land: off, not a guess.
        out["reason"] = "off"
        return out
    if str(state.get("checkin_day") or "") == proactive.day_key(now):
        out["reason"] = "done"
        return out
    if quiet_now(cfg, now, lane_windows):
        out["reason"] = "quiet"
        return out
    if in_flight:
        out["reason"] = "in_flight"
        return out
    if now < out["at"]:
        out["reason"] = "early"
        return out
    last = float(state.get("last_send") or 0.0)
    if last and now - last < GAP_SEC:
        # Any proactive message resets the clock: the check-in never stacks
        # on top of an observation the owner just received.
        out["reason"] = "early"
        return out
    gate = proactive.check(cfg, state, now=now, lane="checkin")
    if not gate.get("ok"):
        out["reason"] = "cap"
        out["gate"] = str(gate.get("reason") or "")
        return out
    out["ok"] = True
    return out


OUTCOMES = ("sent", "nothing", "held")


def note(state: dict, outcome: str, now: float, reason: str = "") -> dict:
    """Record what the lane last DID (car B-6: the console card had no way to
    say "ran / skipped / held"). A closed outcome vocabulary, a whole-second
    stamp and a bounded reason word — never the reply, never a source, never
    a path. An unknown outcome leaves the state untouched (the caller is
    buggy, not the owner)."""
    if outcome not in OUTCOMES:
        return dict(state or {})
    out = dict(state or {})
    out["checkin_last"] = {"at": int(now), "outcome": outcome,
                           "reason": str(reason or "")[:40]}
    return out


def last(state: dict) -> dict:
    """The card's view: {at, outcome, reason} with the vocabulary enforced on
    READ too (a hand-edited file can only shrink what is shown)."""
    row = (state or {}).get("checkin_last")
    if not isinstance(row, dict):
        return {"at": 0, "outcome": "", "reason": ""}
    try:
        at = int(row.get("at") or 0)
    except (TypeError, ValueError):
        at = 0
    outcome = str(row.get("outcome") or "")
    if outcome not in OUTCOMES:
        outcome = ""
    return {"at": max(0, at), "outcome": outcome,
            "reason": str(row.get("reason") or "")[:40]}


def stamp(state: dict, *, now: float) -> dict:
    """The lane's own once-a-day mark, on top of the budget state.

    `proactive.spend` owns the counters; this only records which Beijing day
    the check-in used, so the next minute's `due()` answers "done"."""
    out = dict(state or {})
    out["checkin_day"] = proactive.day_key(now)
    return out


# ------------------------------------------------------------------ reply --
def is_nothing(reply: object) -> bool:
    """Is this reply the contract's own NOTHING?

    Tolerant on shape, strict on meaning: full-width letters, case, edges and
    trailing punctuation all count (`NOTHING`, `nothing.`, `ＮＯＴＨＩＮＧ！`),
    an EMPTY reply counts, and a multi-line reply counts only when EVERY
    non-empty line is NOTHING — a NOTHING line followed by real text is real
    text, so content is never dropped on a technicality."""
    text = unicodedata.normalize("NFKC", str(reply or ""))
    lines = [ln.strip(_NOTHING_EDGES).strip() for ln in text.splitlines()]
    kept = [ln for ln in lines if ln]
    if not kept:
        return True
    return all(ln.upper() == "NOTHING" for ln in kept)


def clip(reply: object, limit: int = REPLY_CAP) -> str:
    """The hard bound: strip the edges, cut at `limit` characters, strip the
    cut again. No rewrite, no ellipsis, no summarising — the caller sends
    exactly this string."""
    text = str(reply or "").strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[:limit].rstrip()


def clean(text: object, limit: int = PROMPT_LINE_CAP) -> str:
    """One fragment -> prompt-safe text: credential shapes masked, paths and
    id-shaped digit runs replaced, whitespace collapsed, bounded."""
    out = str(text or "")
    out, _hits = redact.mask_secrets(out)      # pure regex; the VALUE is masked
    out = _PATH_RE.sub("[path]", out)
    out = _ID_RE.sub("[id]", out)
    out = " ".join(out.split())
    return out[:limit].strip()


# ---------------------------------------------------------------- sources --
def tail_text(rows, limit: int = PROMPT_TAIL_CAP) -> str:
    """Bounded plain-text excerpt of a transcript tail (oldest first).

    Read-only formatting, never a store read: the caller decides which rows
    (usually the newest session's last few). A row's text is its `content`
    when that is a string, or the concatenated text parts of a block list —
    anything else contributes nothing, so a malformed row is noise-free."""
    parts: list[str] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        role = str(row.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        content = row.get("content")
        if isinstance(content, list):
            content = " ".join(
                str(block.get("text") or "") for block in content
                if isinstance(block, dict) and isinstance(block.get("text"), str))
        elif not isinstance(content, str):
            continue                       # unusable row: contributes nothing
        text = clean(content, limit)
        if text:
            parts.append(f"{role}: {text}")
    out = " | ".join(parts)
    return out[:limit].rstrip()


def build_prompt(cfg: dict, *, tags=(), findings=(), thread_tail: str = "",
                 lang_name: str = DEFAULT_LANG_NAME) -> str:
    """The ONE prompt for the ONE turn: sources in priority order, an
    explicit NOTHING contract, an explicit no-tools rule, an explicit
    character bound and the owner's own language.

    Every fragment passes `clean()` first, so a credential, a filesystem path
    or a chat id picked up from a session tail can never reach the model."""
    tags = [clean(t, 40) for t in (tags or ())]
    tags = [t for t in tags if t][:PROMPT_TAG_CAP]
    findings = [clean(f, PROMPT_LINE_CAP) for f in (findings or ())]
    findings = [f for f in findings if f][:PROMPT_FINDING_CAP]
    tail = clean(thread_tail, PROMPT_TAIL_CAP)
    lang = clean(lang_name, 40) or DEFAULT_LANG_NAME
    interests = ", ".join(tags) if tags else "(none recorded)"
    observations = ("; ".join(findings) if findings
                    else "(none undelivered today)")
    conversation = tail if tail else "(no recent conversation)"
    return (
        f"You are the owner's own agent. Write ONE short message the owner "
        f"did not ask for. Speak in {lang}.\n"
        "\n"
        "Rules:\n"
        f"- Keep the whole message under {REPLY_CAP} characters, at most two "
        "sentences of plain prose. No lists, no headings, no preamble.\n"
        "- Do not call any tool. Do not mention these rules, your sources or "
        "your own process.\n"
        "- If there is nothing worth saying, answer with exactly this word "
        "and nothing else: NOTHING\n"
        "\n"
        "What you have to work with, most relevant first:\n"
        f"1. Interests the owner allowed: {interests}\n"
        f"2. Observations not yet sent: {observations}\n"
        f"3. How the last conversation ended: {conversation}\n"
    )
