"""mycore.route — the same question, the cheapest mind that can answer it (car V-3).

Source of the requirement: the prior art survey's V-3 row (owner-only vault,
`docs/research/violoop_competitive_survey.md` — not shipped). It named the
thing this product did not have: every message went to the most capable (and
most expensive) model, whether it was "what time is it in Tokyo" or "prove
that this migration is reversible".

This module is the DECISION half, and it is deliberately tiny and DUMB:

    three slots  `instant` is the cheap model, `standard` is the model the
                 owner configured, `deep` is that same model with its thinking
                 raised. Nothing else exists.
    one order    a fixed, ordered rule list reads facts the turn ALREADY has
                 (the words themselves, an attachment, a code fence, how deep
                 the conversation is, what this shape of question did last
                 time). No second model call ever classifies a question —
                 spending a call to save a call is how a saving becomes a
                 cost.
    a ledger     per QUESTION SHAPE: how many turns each slot answered, how
                 many tokens those turns really spent, and how often the owner
                 came back on the same question (the only trustworthy signal
                 that the cheap answer was not enough).

Contracts (asserted by `mycore/tests/run.py` `route:` lane):

* PURE POLICY. Every function that decides takes plain data and returns a
  plain dict or a new document: no clock (the caller passes `now`), no file,
  no network, no locale, no model client. The caller gathers the facts.
* NO EXTRA CALL. Classification reads characters, counters and flags. There
  is no `ask()` here and no HTTP; a route that needed the model to route
  would be a second cost, not a saving.
* HONEST MONEY. What the capable model WOULD have spent on the same words is
  not measurable from here (a different tokenizer, a different answer), so
  `saved.tokens` and `saved.money` answer `None` with the reason code
  `unmeasured` while `moved` / `moved_tokens` report what the cheap slot
  really spent. A number nobody can check is worse than "not known yet".
* NO CHEAP MODEL, NO PRETENDING. Without `route.cheap_model` the policy never
  answers `instant`: it answers `standard` and says why, and the console says
  the same sentence. A product that claims a saving it never made is the
  defect this contract exists to prevent.
* LEARNED CAUTION, NOT CONFIDENCE. One comeback on a shape (`escalated`)
  puts that shape on the avoided list; `SHAPE_CLEAN` clean turns in a row
  take it off again. The counts are never deleted, so the history stays
  readable.
* BOUNDED LEDGER. `MAX_SHAPES` shapes (oldest by `last` pruned), four
  counters per slot. A file a machine carries must not grow without end.

English-only source (repo i18n policy); the words a person reads live in the
locale packs under `route.*`, and so do the deep-question cues — the module
receives them (`cues=`) because a policy that hard-codes one language's words
is a policy that quietly stops working in the other.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile state seam)

ROUTE_FILE = "route.json"
STATE_VERSION = 1

# The three slots, cheapest first. The order is also the escalation order: a
# turnaround may only move a question UP this tuple, never down.
SLOTS: tuple[str, ...] = ("instant", "standard", "deep")

# What each slot IS, stated once as data so the console has no second opinion.
SLOT_SPECS: dict[str, dict] = {
    "instant": {"model": "cheap", "thinking": None,
                "needs": "route.cheap_model"},
    "standard": {"model": "main", "thinking": None, "needs": ""},
    "deep": {"model": "main", "thinking": "raised",
             "needs": "a model that accepts a reasoning setting"},
}

# Shipped block. `enabled: true` with an empty `cheap_model` means the whole
# car is inert by construction (see `armed`): the product never routes a turn
# to a model the owner did not name.
DEFAULT_SETTINGS: dict = {"enabled": True, "cheap_model": "",
                          "deep_thinking": "high"}
SETTINGS_KEYS: tuple[str, ...] = tuple(DEFAULT_SETTINGS)
DEEP_THINKING_LEVELS: tuple[str, ...] = ("low", "medium", "high")

# Length bands. They are ordinals, not thresholds anyone tuned: below 80
# characters a message is a question ("what time is it in Tokyo"), at 400 it
# is a paragraph, and anything in between is the everyday middle.
SHORT_CHARS = 80
LONG_CHARS = 400
# Turns of history after which the conversation itself is the cost driver
# (a long thread carries context, and context is what a cheap answer pays for
# too).
HISTORY_TURNS = 6
# Clean turns that take an avoided shape off the list again.
SHAPE_CLEAN = 10
MAX_SHAPES = 32
MAX_CUES = 64
CUE_MIN_CHARS = 2
CUE_MAX_CHARS = 40
CUE_SPLIT_RE = re.compile(r"[,;]")

MODEL_MAX = 120
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")
# A shape key is four characters and nothing else: an ordinal band, whether an
# attachment rode the turn, whether a code fence did, and whether it was the
# first turn of the conversation. A closed grammar means the ledger cannot
# acquire a sentence somebody typed.
SHAPE_RE = re.compile(r"^[sml][a-][c-][fr]$")
SHAPE_BANDS: dict[str, str] = {"s": "short", "m": "medium", "l": "long"}
FENCE_RE = re.compile(r"```")


# --------------------------------------------------------------- settings ---
def settings_block(raw: object) -> tuple[dict, str]:
    """The settings `route` block -> (clean block, parse error text).

    Absent answers the shipped defaults. An unknown key is a refusal, never
    silently dropped (a typo must not look like a working switch), and the two
    values a person can type are validated here rather than at the call site,
    because the console write and the tool's read must not disagree about what
    is legal."""
    if raw is None:
        return dict(DEFAULT_SETTINGS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULT_SETTINGS), "route must be an object"
    unknown = sorted(set(raw) - set(SETTINGS_KEYS))
    if unknown:
        return dict(DEFAULT_SETTINGS), "unknown route key: " + ", ".join(unknown)
    clean = dict(DEFAULT_SETTINGS)
    if "enabled" in raw:
        if not isinstance(raw["enabled"], bool):
            return dict(DEFAULT_SETTINGS), "route.enabled must be true|false"
        clean["enabled"] = raw["enabled"]
    if "cheap_model" in raw:
        value = raw["cheap_model"]
        if not isinstance(value, str):
            return dict(DEFAULT_SETTINGS), "route.cheap_model must be a string"
        value = value.strip()
        # "" is legal and means "no cheap model" — the shipped state. A name
        # that could not be a model id is refused instead of truncated.
        if value and (len(value) > MODEL_MAX or not MODEL_RE.match(value)):
            return (dict(DEFAULT_SETTINGS),
                    "route.cheap_model must be a model id (letters, digits, "
                    ". _ : / @ + -)")
        clean["cheap_model"] = value
    if "deep_thinking" in raw:
        value = raw["deep_thinking"]
        if value not in DEEP_THINKING_LEVELS:
            return (dict(DEFAULT_SETTINGS),
                    "route.deep_thinking must be one of: "
                    + "|".join(DEEP_THINKING_LEVELS))
        clean["deep_thinking"] = value
    return clean, ""


def live_settings(repo: Path | None = None) -> tuple[dict, str]:
    """The block as this machine stores it. An unreadable settings file is an
    error string, never a crash: a read face must answer something."""
    try:
        doc = json.loads(pp.settings_path(repo or REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULT_SETTINGS), "unreadable settings"
    raw = doc.get("route") if isinstance(doc, dict) else None
    return settings_block(raw)


def armed(block: object) -> tuple[bool, str]:
    """Can this machine route at all -> (armed, reason code).

    Two independent facts, and BOTH must hold: the switch is on, and a cheap
    model is named. `""` means armed; `switched-off` / `no-cheaper-model`
    mean the policy answers `standard` for every turn and the console says so
    instead of showing a saving that never happened."""
    clean, _err = settings_block(block if block is not None else None)
    if not clean["enabled"]:
        return False, "switched-off"
    if not clean["cheap_model"]:
        return False, "no-cheaper-model"
    return True, ""


# ------------------------------------------------------------------ shape ---
def count_blocks(text: object) -> int:
    """How many fenced code blocks a message carries (0..99).

    A fence count is a SHAPE fact, not a content read: half the fences, capped,
    is as much as any rule here may know about somebody's code."""
    if not isinstance(text, str):
        return 0
    return min(99, len(FENCE_RE.findall(text)) // 2)


def _count(value: object) -> int:
    """A non-negative count, or 0. Bools and junk are not counts."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def shape_of(text: object, *, attachments: object = 0, code_blocks: object = None,
             history_turns: object = 0) -> str:
    """This question's SHAPE as a four-character code (pure).

    `s|m|l` (length band) + `a|-` (attachment) + `c|-` (code fence) + `f|r`
    (first turn of the conversation / a later turn). The shape is what the
    ledger remembers: not the words, never the words — two different questions
    of the same shape are the same measurement, which is exactly what makes
    "this kind of question failed last time" possible without storing text."""
    if code_blocks is None:
        code_blocks = count_blocks(text)
    chars = len(text) if isinstance(text, str) else 0
    band = "s" if chars < SHORT_CHARS else ("m" if chars < LONG_CHARS else "l")
    attach = "a" if _count(attachments) else "-"
    code = "c" if _count(code_blocks) else "-"
    turn = "f" if _count(history_turns) <= 0 else "r"
    return band + attach + code + turn


def shape_parts(shape: object) -> dict:
    """A shape code -> the facts it stands for, or {} when it is not a shape.

    The exact inverse of `shape_of` for the three facts it encodes, so the
    console never has to explain a code by guessing at it."""
    if not isinstance(shape, str) or not SHAPE_RE.match(shape):
        return {}
    return {"len": SHAPE_BANDS[shape[0]],
            "attachments": shape[1] == "a",
            "code": shape[2] == "c",
            "first": shape[3] == "f"}


def clean_cues(raw: object) -> tuple[str, ...]:
    """Cue words -> a bounded, deduplicated, lower-case tuple (pure).

    The words come from the locale packs (both languages at once — the policy
    never guesses which language it is reading), so this function does not know
    a single one of them.

    A cue is a PHRASE: `think harder` is one cue, not two, because `harder`
    alone (like `time`) would fire on ordinary questions. So the delimiters are
    commas and semicolons; a cue written in a script that separates words with
    spaces is split on those spaces instead (a Chinese cue has no commas
    between its words). Anything empty, longer than a phrase, or not a string
    is dropped, and only the first `MAX_CUES` survive — a hand-edited pack must
    not be able to turn every turn into a dictionary scan."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return ()
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        for piece in CUE_SPLIT_RE.split(item):
            piece = piece.strip()
            if not piece:
                continue
            words = [piece] if piece.isascii() else piece.split()
            for word in words:
                cue = word.strip().lower()
                if len(cue) < CUE_MIN_CHARS or len(cue) > CUE_MAX_CHARS \
                        or cue in out:
                    continue
                out.append(cue)
                if len(out) >= MAX_CUES:
                    return tuple(out)
    return tuple(out)


def deep_cue(text: object, cues: object = None) -> str | None:
    """The cue this message carries, or None (pure).

    A cue is a word test, deliberately dumb: "think carefully", "compare", the
    words a person uses when they want the careful answer. An ASCII cue matches
    on word edges — a cue `prove` must not fire on `improve` — while a cue in a
    script without spaces (Chinese, for one) matches as a substring, which is
    the only way it can match at all. An empty or missing cue list means the
    rules fall back to length alone, never to a guess about intent."""
    if not isinstance(text, str) or not text:
        return None
    haystack = text.lower()
    for cue in clean_cues(cues):
        if cue.isascii():
            pattern = r"(?<![a-z0-9])" + re.escape(cue) + r"(?![a-z0-9])"
            if re.search(pattern, haystack):
                return cue
        elif cue in haystack:
            return cue
    return None


def same_question(old: object, new: object) -> bool:
    """Are these two messages the SAME question, asked again (pure)?

    The owner's second attempt is the only honest signal that the first answer
    was not enough — and the second attempt usually arrives reworded: the same
    words plus a detail, or the same words minus a typo. So the test is on WORD
    SETS, not on exact text: identical after normalisation, or (with at least
    three words on both sides) sharing at least 60% of the smaller message's
    words. Short messages are compared exactly, because "yes" and "no" have no
    overlap to measure and guessing there would be worse than not knowing."""
    left, right = _words(old), _words(new)
    if not left or not right:
        return False
    if left == right:
        return True
    if len(left) < 3 or len(right) < 3:
        return False
    shared = len(set(left) & set(right))
    return shared / min(len(set(left)), len(set(right))) >= 0.6


WORD_CAP = 200
WORD_SPLIT_RE = re.compile(r"\W+", re.UNICODE)


def _words(text: object) -> list[str]:
    """A message -> its lower-case words, bounded (pure).

    Nothing is stored: this exists for the length of one comparison, so the
    ledger never holds the owner's words."""
    if not isinstance(text, str) or not text:
        return []
    return [w for w in WORD_SPLIT_RE.split(text.lower()) if w][:WORD_CAP]


# ---------------------------------------------------------------- ledger ----
def empty() -> dict:
    return {"v": STATE_VERSION, "shapes": {}}


def _slot_counter() -> dict:
    return {"turns": 0, "in": 0, "out": 0, "esc": 0}


def normalise(doc: object) -> dict:
    """A decoded file (or anything else) -> a document this module can trust.

    Unknown keys, malformed counters, a shape code outside the four-character
    grammar and an unbounded map are all DROPPED rather than repaired by
    guesswork: the ledger is bookkeeping, and losing one unreadable row beats
    inventing one."""
    out = empty()
    if not isinstance(doc, dict):
        return out
    shapes = doc.get("shapes")
    if not isinstance(shapes, dict):
        return out
    kept: list[tuple[str, dict]] = []
    for key, raw in shapes.items():
        if not isinstance(key, str) or not SHAPE_RE.match(key):
            continue
        if not isinstance(raw, dict):
            continue
        row: dict = {"first": _stamp(raw.get("first")), "last": _stamp(raw.get("last")),
                     "clean": _count(raw.get("clean")), "slots": {}}
        slots = raw.get("slots")
        if isinstance(slots, dict):
            for slot in SLOTS:
                counter = slots.get(slot)
                if not isinstance(counter, dict):
                    continue
                clean = _slot_counter()
                clean["turns"] = _count(counter.get("turns"))
                clean["in"] = _count(counter.get("in"))
                clean["out"] = _count(counter.get("out"))
                clean["esc"] = min(_count(counter.get("esc")), clean["turns"])
                row["slots"][slot] = clean
        kept.append((key, row))
    kept.sort(key=lambda kv: kv[1]["last"])
    for key, row in kept[-MAX_SHAPES:]:
        out["shapes"][key] = row
    return out


def _stamp(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        val = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if val != val or val in (float("inf"), float("-inf")):
        return 0.0
    return val


def load(state_dir: str | Path | None = None) -> dict:
    """The ledger on this machine. A missing, unreadable or corrupt file is an
    empty ledger — never an exception into a turn."""
    try:
        raw = json.loads(store_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty()
    return normalise(raw)


def save(doc: dict, state_dir: str | Path | None = None) -> bool:
    """Atomic replace (tmp + rename), 0600 in a 0700 folder. A failure answers
    False, never raises: a bookkeeping file must not break a turn."""
    path = store_path(state_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(normalise(doc), ensure_ascii=False,
                                  indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return True
    except OSError:
        return False


def state_root(state_dir: str | Path | None = None) -> Path:
    return Path(state_dir) if state_dir is not None else pp.state_dir(REPO)


def store_path(state_dir: str | Path | None = None) -> Path:
    return state_root(state_dir) / ROUTE_FILE


# ------------------------------------------------------------- observation ---
def shape_avoided(doc: dict, shape: object) -> bool:
    """Is this shape on the avoided list right now (pure)?

    A shape is avoided while it has at least one comeback and fewer than
    `SHAPE_CLEAN` clean turns since the LAST one. Both facts are counters
    written by `record`, so the verdict cannot drift away from the numbers the
    console prints."""
    code = shape if isinstance(shape, str) else shape_of("")
    row = (normalise(doc)["shapes"].get(code) or {})
    esc = sum(_count(c.get("esc")) for c in (row.get("slots") or {}).values())
    return esc > 0 and _count(row.get("clean")) < SHAPE_CLEAN


def record(doc: dict, shape: object, slot: object, *,
           tokens_in: object = 0, tokens_out: object = 0,
           escalated: object = False, now: float | None = None) -> tuple[dict, dict]:
    """Write down ONE turn: (new document, the row it touched).

    Refused instead of written: a shape that is not a shape, a slot that does
    not exist, and a non-boolean `escalated` (nobody can report half a
    comeback). A refusal changes nothing and names itself, so a caller with a
    typo learns that nothing happened.

    `escalated=True` is the owner coming back on the same question — a
    re-ask, an edit-and-resend, or a turn that died. It is the ONLY signal the
    machine trusts about the cheap answer's quality, and it costs nothing but
    the counter."""
    stamp = float(now if now is not None else time.time())
    if not isinstance(shape, str) or not SHAPE_RE.match(shape):
        return normalise(doc), {"refused": "bad-shape"}
    if slot not in SLOTS:
        return normalise(doc), {"refused": "bad-slot"}
    if not isinstance(escalated, bool):
        return normalise(doc), {"refused": "bad-escalated"}
    out = normalise(doc)
    row = out["shapes"].get(shape)
    if row is None:
        row = {"first": stamp, "last": stamp, "clean": 0, "slots": {}}
        out["shapes"][shape] = row
    counter = row["slots"].setdefault(slot, _slot_counter())
    counter["turns"] += 1
    counter["in"] += _count(tokens_in)
    counter["out"] += _count(tokens_out)
    row["last"] = stamp
    if escalated:
        counter["esc"] = min(counter["esc"] + 1, counter["turns"])
        row["clean"] = 0             # the caution starts over: something came back
    else:
        row["clean"] = min(_count(row.get("clean")) + 1, SHAPE_CLEAN)
    out = normalise(out)             # bounds + trims, one place only
    row = out["shapes"].get(shape, row)
    return out, shape_facts(shape, row)


def shape_facts(shape: str, row: dict) -> dict:
    """One shape row -> the numbers the console and the tool report."""
    counters = row.get("slots") or {}
    turns = sum(_count(c.get("turns")) for c in counters.values())
    esc = sum(_count(c.get("esc")) for c in counters.values())
    facts = {"shape": shape, "turns": turns, "escalations": esc,
             "clean": _count(row.get("clean")), "slots": {}}
    facts.update(shape_parts(shape))
    for slot in SLOTS:
        counter = counters.get(slot)
        if counter is None:
            continue
        facts["slots"][slot] = {"turns": _count(counter.get("turns")),
                                "in": _count(counter.get("in")),
                                "out": _count(counter.get("out")),
                                "esc": _count(counter.get("esc"))}
    facts["avoided"] = esc > 0 and _count(row.get("clean")) < SHAPE_CLEAN
    return facts


def forget(doc: dict, shape: object) -> tuple[dict, bool]:
    """Forget one shape (new document, whether anything was there). The memory
    is a convenience; the owner must be able to take it back."""
    out = normalise(doc)
    if not isinstance(shape, str) or shape not in out["shapes"]:
        return out, False
    out["shapes"].pop(shape, None)
    return out, True


# ------------------------------------------------------------------ choose ---
def choose(text: object, *, history_turns: object = 0, attachments: object = 0,
           code_blocks: object = None, feels_hard: object = False,
           block: object = None, cues: object = None, doc: object = None) -> dict:
    """Which slot should answer this turn, and why (pure).

    Answers the same shape whether or not anything is configured:

        {"slot", "why", "shape", "armed", "avoided", "model", "thinking",
         "cue", "note"}

    `why` is a locale-free code the console maps to its own sentence:
    `switched-off` | `deep-cue` | `hard-flag` | `attachment` | `code` |
    `long` | `history` | `avoided-shape` | `cheapest` | `no-cheaper-model`.

    The rule ORDER is the whole policy, and it is fixed: a deliberate request
    for care wins over length, an obvious cost driver wins over cheapness, and
    a shape that came back last time wins over cheapness too. `instant` is
    therefore the LAST possibility, never the default."""
    clean, cfg_err = settings_block(block)
    is_armed, arm_why = armed(clean)
    if code_blocks is None:
        code_blocks = count_blocks(text)
    shape = shape_of(text, attachments=attachments, code_blocks=code_blocks,
                     history_turns=history_turns)
    avoided = shape_avoided(doc or empty(), shape)
    cue = deep_cue(text, cues)
    thinking = clean["deep_thinking"]
    out = {"shape": shape, "armed": is_armed, "avoided": avoided,
           "cue": cue, "note": ""}
    if cfg_err:
        out["note"] = cfg_err
    if not clean["enabled"]:
        slot, why = "standard", "switched-off"
    elif cue is not None:
        slot, why = "deep", "deep-cue"
    elif bool(feels_hard):
        slot, why = "deep", "hard-flag"
    elif _count(attachments):
        slot, why = "standard", "attachment"
    elif _count(code_blocks):
        slot, why = "standard", "code"
    elif isinstance(text, str) and len(text) >= LONG_CHARS:
        slot, why = "standard", "long"
    elif _count(history_turns) > HISTORY_TURNS:
        slot, why = "standard", "history"
    elif avoided:
        slot, why = "standard", "avoided-shape"
    elif is_armed:
        slot, why = "instant", "cheapest"
    else:
        slot, why = "standard", "no-cheaper-model"
        if not out["note"]:
            out["note"] = ("no cheaper model is configured, so this turn costs "
                           "what it always cost")
    spec = SLOT_SPECS[slot]
    out.update({"slot": slot, "why": why, "model": spec["model"],
                "thinking": (thinking if spec["thinking"] else None)})
    return out


# ---------------------------------------------------------------- read face -
def slots_report(doc: dict) -> list[dict]:
    """Per-slot totals across every shape — the console's three rows.

    `rate` is the COMEBACK rate (how often a turn on this slot was followed by
    the owner asking the same thing again) and answers None until that slot has
    answered something. None is not zero: an unused slot is not a bad slot."""
    rows = normalise(doc)["shapes"]
    out: list[dict] = []
    for slot in SLOTS:
        turns = tokens_in = tokens_out = esc = 0
        for row in rows.values():
            counter = (row.get("slots") or {}).get(slot) or {}
            turns += _count(counter.get("turns"))
            tokens_in += _count(counter.get("in"))
            tokens_out += _count(counter.get("out"))
            esc += _count(counter.get("esc"))
        out.append({"slot": slot,
                    "model": SLOT_SPECS[slot]["model"],
                    "needs": SLOT_SPECS[slot]["needs"],
                    "turns": turns, "tokens_in": tokens_in,
                    "tokens_out": tokens_out, "escalations": esc,
                    "rate": (round(min(esc, turns) / turns, 2) if turns else None)})
    return out


def summary(doc: dict, block: object = None) -> dict:
    """The console's read model: the three slots, the shapes, the honest money.

    No paths, no message text, no model key — shape codes and numbers only, and
    `saved` answers None with the reason `unmeasured` because what the capable
    model would have spent on the same words is not a fact this machine holds.
    `moved` / `moved_tokens` are what the cheap slot really answered, which IS
    a fact."""
    clean = normalise(doc)
    cfg, cfg_err = settings_block(block)
    is_armed, arm_why = armed(cfg)
    slots = slots_report(clean)
    moved = next((s["turns"] for s in slots if s["slot"] == "instant"), 0)
    moved_in = next((s["tokens_in"] for s in slots if s["slot"] == "instant"), 0)
    moved_out = next((s["tokens_out"] for s in slots if s["slot"] == "instant"), 0)
    rows = [shape_facts(shape, row) for shape, row in clean["shapes"].items()]
    rows.sort(key=lambda r: (r["turns"], r["clean"]), reverse=True)
    return {"enabled": cfg["enabled"], "armed": is_armed, "why": arm_why,
            "config_error": cfg_err or None,
            "cheap_model": cfg["cheap_model"],
            "deep_thinking": cfg["deep_thinking"],
            "shapes": len(clean["shapes"]),
            "avoided": sum(1 for r in rows if r["avoided"]),
            "slots": slots,
            "moved": moved,
            "moved_tokens": {"in": moved_in, "out": moved_out},
            "saved": {"tokens": None, "money": None, "why": "unmeasured"},
            "top": [{k: v for k, v in r.items() if k != "slots"}
                    for r in rows[:MAX_SHAPES]]}


def export_rows(doc: dict) -> list[dict]:
    """Every shape with its numbers, busiest first — plain data for a later car
    that may want to sign a routing policy as a skill."""
    clean = normalise(doc)
    rows = [shape_facts(shape, row) for shape, row in clean["shapes"].items()]
    rows.sort(key=lambda r: (r["turns"], r["clean"]), reverse=True)
    return rows
