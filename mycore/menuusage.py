"""mycore.menuusage — the local action counter behind the adaptive menu.

Design authority: docs/design/adaptive_menu_design.md §2.3 (car N-B).

One file, counts only: `<state>/usage/actions.json`

    {"version": 1,
     "actions": {"cmd:image": {"n": 12, "last": 1767000000},
                 "tool:generate_image": {"n": 11, "last": 1766999000}},
     "days": {"cmd:image": {"2026-12-08": 3, "2026-12-07": 2}},
     "shortcuts": ["cmd:image"],
     "updated": 1767000000}

The question this module answers is narrow on purpose: *which action does the
owner reach for, and how often*. It never answers "what did he say", "which
file", "which query" — the file may not carry a message, a prompt, a path, a
search term or anything else the owner typed. Nothing finer than a day is
kept for the window ring (`last` is a whole-second stamp but says only WHEN,
never WHAT).

Contracts (asserted by mycore/tests/run.py `menuusage:` lane):

* CLOSED VOCABULARY. An action id is one of five shapes and never free text:

    cmd:<name>            a bot command the dispatcher ran
    menu:<page>[:<item>]  an inline-menu navigation or pick
    tool:<name>           a tool the agent actually called
    skill:<slug>          a skill the router put in front of the loop
    panel:<id>            a console panel that was opened

  Anything else is refused with one `USAGE_ERR` line and NO write, so a
  hand-made string can never become a menu entry later (design N4).
* COUNTING CANNOT BREAK THE THING IT COUNTS. Every entry point returns a
  dict and swallows its own failures: a read-only state dir, a corrupt file
  or a full disk costs one log line, never a turn (the same posture
  `mycore.proactive` takes with the budget).
* BOUNDS EVERYWHERE (N6): <=200 action ids (least-recently-used dropped, one
  `USAGE_DROP` line each), a 90-day ring, <=6 shortcuts, a <=64 KB file, and
  an atomic `tmp + os.replace` write.
* A CORRUPT FILE IS RESET, NOT TRUSTED and not silently mistaken for an
  empty history: the reset is announced with `USAGE_ERR err=<word>`; a
  healthy file is never cleared by a failed read of something else.
* THE SWITCH IS A COUNTER SWITCH. `mycore.menu.record` ships ON (a local
  counter is the same trust class as the turn audit); with it off this
  module writes NOTHING — the file's mtime does not move, and the existing
  history simply stays where it is until the owner clears it.

This module holds no model client and no transport (AST-asserted): it is a
file and a vocabulary, nothing else.

Car N-C adds the DERIVATION half at the bottom of the file: `derive()` turns
one snapshot into the FREQUENT plan (closed template registry, 7-day
threshold, count/recency ranking, `idle_days` decay, delete-suppression),
`sync()` is its one writer and `suppress()` records a delete. The planning
half is PURE — the same file, the same rules, no new counter and no second
file.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Callable

from lib import profile_paths as pp  # noqa: E402  (profile settings/state seam)

REPO = Path(__file__).resolve().parent.parent


def day_key(now: float) -> str:
    """The Beijing calendar day a count belongs to.

    The ONE clock, borrowed from `mycore.proactive` rather than re-derived: a
    second day-cut here could disagree with the budget's by eight hours. The
    import is deferred because `mycore.proactive` pulls `mycore.sniff` ->
    `mycore.mission` -> `mycore.loop` -> `mycore.tools`, which imports THIS
    module — a module-level import would close that circle.
    """
    from .proactive import day_key as _beijing_day  # noqa: PLC0415
    return _beijing_day(now)

STATE_DIR = "usage"
STATE_FILE = "actions.json"
STATE_VERSION = 1

# ---------------------------------------------------------------- grammar ---
CONFIG_KEYS = frozenset({"record", "auto_add", "auto_rank", "threshold",
                         "max_shortcuts", "idle_days"})
DEFAULT_SETTINGS: dict = {
    # COUNTER switch. ON: a local count of the owner's own actions, the same
    # trust class as the turn audit. OFF: zero writes (design N3).
    "record": True,
    # BEHAVIOUR switch. OFF: the dog may propose a shortcut but never create
    # one by itself (propose-don't-act, the A-3 posture). Car N-C owns the
    # creating half; this car only ships the switch and the file field.
    "auto_add": False,
    # ORDER switch: whether FREQUENT is sorted by the last 7 days.
    "auto_rank": True,
    "threshold": 5,          # 2..50 uses in the window before a shortcut
    "max_shortcuts": 6,      # 0..6 (the keyboard's own row budget)
    "idle_days": 30,         # 7..365 before an idle shortcut is dropped
}

PREFIXES = ("cmd", "menu", "tool", "skill", "panel")
ACTION_MAX_CHARS = 96
SEGMENT_MAX_CHARS = 48        # tool/skill/panel tails
NAME_MAX_CHARS = 32           # cmd/menu tails (command names, page names)

MAX_ACTIONS = 200             # action ids kept (LRU beyond this)
DAY_WINDOW = 7                # per-action day counters kept for `top()`
MAX_DAY_SPAN = 90             # the ring: nothing older than 90 days
MAX_SHORTCUTS = 6             # N-C output bound (0 = none)
MAX_STATE_BYTES = 64_000      # the file bound

THRESHOLD_MIN, THRESHOLD_MAX = 2, 50
SHORTCUTS_MAX = 6
IDLE_MIN, IDLE_MAX = 7, 365
PROPOSALS_MAX = 3             # design 2.5: propose the top three, no more

# ------------------------------------------------------------- templates ---
# Car N-C (design 2.4): the CLOSED template registry. A shortcut is never a
# model-generated label and never owner text — it is one of these seven
# names, and each name declares exactly which closed action ids may stand
# for it. "The dog may decide WHETHER a shortcut exists, never invent WHAT it
# does" (decision N4), so `derive()` can only ever produce a member of this
# dict.
#
# `menu:cmd:<name>` and `menu:shortcut:<idx>` are deliberately NOT listed:
# tapping a button runs the command, and the command dispatcher already
# counts `cmd:<name>` — counting the tap as well would count one reach twice.
SHORTCUT_TEMPLATES: dict = {
    # opens the image composer (console) / asks for a description, then runs
    # the generate_image tool (bot)
    "image": ("cmd:image", "tool:generate_image", "panel:image"),
    "research": ("cmd:research", "tool:deep_research", "panel:mission"),
    "status": ("cmd:status",),
    "sessions": ("cmd:sessions", "cmd:reset", "cmd:rewind"),
    "memory": ("cmd:memory", "cmd:learn", "cmd:forget"),
    "voice": ("cmd:voice", "menu:voice", "menu:cast", "menu:tone"),
    "cron": ("cmd:cron",),
}
TEMPLATE_NAMES: tuple = tuple(SHORTCUT_TEMPLATES)
# action id -> the ONE template it belongs to (built here, so the reverse
# lookup can never disagree with the registry above)
TEMPLATE_OF: dict = {action: template
                     for template, acts in SHORTCUT_TEMPLATES.items()
                     for action in acts}

_CMD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,%d}$" % (NAME_MAX_CHARS - 1))
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,%d}$" % (SEGMENT_MAX_CHARS - 1))


class MenuUsageError(RuntimeError):
    """Chat-safe failure: a field name and the expected shape, never a value."""


# ---------------------------------------------------------------- grammar ---
def valid(action: object) -> bool:
    """Is this a legal action id? Pure, total, never raises.

    The five prefixes are the whole vocabulary; each tail is a bounded slug
    (`menu` takes one optional item). Nothing else — no spaces, no uppercase,
    no separators beyond the one or two colons — can ever be recorded."""
    if not isinstance(action, str) or not action:
        return False
    if len(action) > ACTION_MAX_CHARS:
        return False
    parts = action.split(":")
    head = parts[0]
    if head not in PREFIXES:
        return False
    tail = parts[1:]
    if head == "menu":
        if len(tail) not in (1, 2):
            return False
        return all(_CMD_RE.match(seg) for seg in tail)
    if len(tail) != 1:
        return False
    if head == "cmd":
        return bool(_CMD_RE.match(tail[0]))
    return bool(_SLUG_RE.match(tail[0]))


def slug(value: object, limit: int = SEGMENT_MAX_CHARS) -> str:
    """One runtime name (a skill directory, a tool name) -> a legal slug.

    The counter is a closed vocabulary, so a name that does not already match
    it is NORMALIZED here (lowercase, `_`/`.`/spaces -> `-`) instead of being
    silently dropped: a skill called `Deep Research` still counts, and the
    recorded id is still an id (never the owner's text — a skill name is the
    product's own word, not the query). Everything else is cut away."""
    text = str(value or "").strip().lower()
    out = []
    for ch in text:
        if ch.isascii() and (ch.isalnum() or ch in "-_"):
            out.append(ch)
        elif ch in " .:/\\":
            out.append("-")
    cleaned = "".join(out).strip("-_")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    return cleaned[:max(1, limit)]


# ----------------------------------------------------------------- config ---
def parse_config(block: object) -> dict:
    """Parse settings `mycore.menu` (first error, shape only, zero echo).

    An absent block returns the shipped defaults — which is also what an
    install that never opened the HABITS card has, so the counter ships on
    and the adaptive half ships off."""
    if block is None:
        return dict(DEFAULT_SETTINGS)
    if not isinstance(block, dict):
        raise MenuUsageError("mycore.menu must be an object")
    unknown = _first_unknown(block)
    if unknown:
        raise MenuUsageError(f"mycore.menu: unknown field '{unknown}'")
    out = dict(DEFAULT_SETTINGS)

    for field in ("record", "auto_add", "auto_rank"):
        if field in block:
            if not isinstance(block[field], bool):
                raise MenuUsageError(
                    f"mycore.menu.{field} must be true/false")
            out[field] = block[field]

    threshold = block.get("threshold", out["threshold"])
    if isinstance(threshold, bool) or not isinstance(threshold, int) \
            or not THRESHOLD_MIN <= threshold <= THRESHOLD_MAX:
        raise MenuUsageError(
            f"mycore.menu.threshold must be an integer in "
            f"{THRESHOLD_MIN}..{THRESHOLD_MAX}")
    out["threshold"] = threshold

    max_shortcuts = block.get("max_shortcuts", out["max_shortcuts"])
    if isinstance(max_shortcuts, bool) or not isinstance(max_shortcuts, int) \
            or not 0 <= max_shortcuts <= SHORTCUTS_MAX:
        raise MenuUsageError(
            f"mycore.menu.max_shortcuts must be an integer in "
            f"0..{SHORTCUTS_MAX}")
    out["max_shortcuts"] = max_shortcuts

    idle = block.get("idle_days", out["idle_days"])
    if isinstance(idle, bool) or not isinstance(idle, int) \
            or not IDLE_MIN <= idle <= IDLE_MAX:
        raise MenuUsageError(
            f"mycore.menu.idle_days must be an integer in "
            f"{IDLE_MIN}..{IDLE_MAX}")
    out["idle_days"] = idle
    return out


def safe_config(block: object) -> tuple[dict, str]:
    """Runtime read: (config, error). A malformed block degrades to the
    shipped defaults and one honest line — the counter never stops counting
    because a hand edit went wrong, and the card never prints a bound the
    module does not enforce."""
    try:
        return parse_config(block), ""
    except MenuUsageError as e:
        return dict(DEFAULT_SETTINGS), str(e)[:160]


def _first_unknown(block: dict) -> str:
    for key in block:
        if key not in CONFIG_KEYS:
            return str(key)[:64]
    return ""


def settings_block(repo: Path | None = None) -> dict:
    """The `mycore.menu` partition. {} on any read/parse failure (fail closed
    on absence — an absent block means the defaults, never a crash)."""
    try:
        doc = json.loads(pp.settings_path(repo or REPO).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    mc = doc.get("mycore")
    block = mc.get("menu") if isinstance(mc, dict) else None
    return block if isinstance(block, dict) else {}


# The switch is read on EVERY tool call and every command, so the resolved
# answer is cached against the settings file's own (mtime, size) — a stat
# per call instead of a parse, and a hand edit is picked up on the next call
# without a restart. `forget_config` is the test seam.
_CACHE: dict = {"key": None, "value": bool(DEFAULT_SETTINGS["record"])}


def record_enabled(repo: Path | None = None) -> bool:
    """Does the owner allow counting right now? (defaults to ON)."""
    path = pp.settings_path(repo or REPO)
    try:
        stat = path.stat()
        key: object = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(path), 0, 0)
    if _CACHE["key"] == key:
        return bool(_CACHE["value"])
    cfg, _err = safe_config(settings_block(repo))
    _CACHE["key"] = key
    _CACHE["value"] = bool(cfg["record"])
    return bool(_CACHE["value"])


def forget_config() -> None:
    """Drop the cached switch (tests and a live settings write)."""
    _CACHE["key"] = None
    _CACHE["value"] = bool(DEFAULT_SETTINGS["record"])


# ------------------------------------------------------------------ state ---
def state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_DIR / STATE_FILE


def fresh_state() -> dict:
    return {"version": STATE_VERSION, "actions": {}, "days": {},
            "shortcuts": [], "suppressed": {}, "updated": 0.0}


def load_state(state_dir: str | Path) -> tuple[dict, str]:
    """Read the counter -> (state, error-word).

    error-word is "" for a healthy read (or an absent file, which is simply
    an empty history) and one of "corrupt" | "oversize" | "shape" when the
    file had to be discarded. The caller logs that word and carries on with a
    fresh state — a broken counter must never break the action it counts."""
    path = state_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return fresh_state(), ""
    if len(raw) > MAX_STATE_BYTES:
        return fresh_state(), "oversize"
    try:
        doc = json.loads(raw)
    except ValueError:
        return fresh_state(), "corrupt"
    except RecursionError:
        # a nesting bomb parses "fine" until the parser gives up: it is a
        # hostile file, not a reason to take the service down with it
        return fresh_state(), "corrupt"
    if not isinstance(doc, dict):
        return fresh_state(), "shape"
    return _normalize(doc), ""


def _normalize(doc: dict) -> dict:
    """Bounds and types of a stored document. Anything unusable is dropped —
    an id that no longer parses never survives into the vocabulary."""
    out = fresh_state()
    actions: dict = {}
    raw_actions = doc.get("actions")
    if isinstance(raw_actions, dict):
        for action, entry in raw_actions.items():
            if not valid(action) or not isinstance(entry, dict):
                continue
            actions[action] = {"n": _int(entry.get("n")),
                               "last": _num(entry.get("last"))}
    raw_days = doc.get("days")
    days: dict = {}
    if isinstance(raw_days, dict):
        for action in actions:
            per = raw_days.get(action)
            if not isinstance(per, dict):
                continue
            kept: dict = {}
            for day, count in per.items():
                if not isinstance(day, str) or not _day_ok(day):
                    continue
                kept[day] = _int(count)
            if kept:
                days[action] = kept
    shortcuts: list[str] = []
    raw_short = doc.get("shortcuts")
    if isinstance(raw_short, list):
        for item in raw_short:
            # Car N-C: the field holds TEMPLATE names (design 2.4), never
            # action ids — an id that no longer belongs to a template is
            # dropped exactly like an unparseable one.
            if valid_shortcut(item) and item not in shortcuts:
                shortcuts.append(item)
    suppressed: dict = {}
    raw_supp = doc.get("suppressed")
    if isinstance(raw_supp, dict):
        for template, count in raw_supp.items():
            if valid_shortcut(template):
                suppressed[template] = max(0, _int(count))
    out["actions"] = actions
    out["days"] = days
    out["shortcuts"] = shortcuts[:MAX_SHORTCUTS]
    out["suppressed"] = suppressed
    out["updated"] = _num(doc.get("updated"))
    return out


def save_state(state_dir: str | Path, state: dict) -> bool:
    """Atomic write (tmp + os.replace), bounded to MAX_STATE_BYTES.

    Over the byte bound the LEAST-RECENTLY-USED ids are dropped until it
    fits, so the file can never grow past its own contract. False on an OS
    failure — the caller leaves the count unrecorded rather than crashing."""
    doc = {
        "version": STATE_VERSION,
        "actions": dict(state.get("actions") or {}),
        "days": dict(state.get("days") or {}),
        "shortcuts": [s for s in (state.get("shortcuts") or [])
                      if valid_shortcut(s)][:MAX_SHORTCUTS],
        "suppressed": {t: max(0, _int(n)) for t, n in
                       (state.get("suppressed") or {}).items()
                       if valid_shortcut(t)},
        "updated": _num(state.get("updated")),
    }
    try:
        payload = json.dumps(doc, separators=(",", ":"), sort_keys=True)
        while len(payload.encode("utf-8")) > MAX_STATE_BYTES \
                and doc["actions"]:
            victim = _lru_victim(doc["actions"])
            if not victim:
                break
            doc["actions"].pop(victim, None)
            doc["days"].pop(victim, None)
            payload = json.dumps(doc, separators=(",", ":"), sort_keys=True)
        path = state_path(state_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return True
    except (OSError, TypeError, ValueError):
        return False


# -------------------------------------------------------------- counting ---
def record(action: object, *, state_dir: str | Path, now: float,
           log: Callable[..., None] | None = None,
           enabled: bool | None = None,
           repo: Path | None = None) -> dict:
    """Count ONE action. Never raises, never blocks, never records content.

    Returns {"ok", "action", "n", "error", "dropped"}. `ok` is False when
    the id is outside the vocabulary (one `USAGE_ERR`, no write) or when the
    counter is switched off (silent — an off switch is not an error)."""
    out = {"ok": False, "action": "", "n": 0, "error": "", "dropped": []}
    if not valid(action):
        out["error"] = "vocabulary"
        _log(log, "USAGE_ERR", "err=vocabulary")
        return out
    if enabled is None:
        enabled = record_enabled(repo)
    if not enabled:
        return out
    try:
        state, err = load_state(state_dir)
        if err:
            _log(log, "USAGE_ERR", f"err={err}")
        stamp = float(now)
        day = day_key(stamp)
        actions = state["actions"]
        entry = actions.get(action) or {"n": 0, "last": 0.0}
        entry = {"n": _int(entry.get("n")) + 1, "last": stamp}
        actions[action] = entry
        per = dict(state["days"].get(action) or {})
        per[day] = _int(per.get(day)) + 1
        state["days"][action] = per
        state["updated"] = stamp
        dropped = prune(state, now=stamp, log=log)
        if not save_state(state_dir, state):
            out["error"] = "write"
            _log(log, "USAGE_ERR", "err=write")
            return out
    except Exception:  # noqa: BLE001 — a counter never breaks an action
        out["error"] = "hook"
        _log(log, "USAGE_ERR", "err=hook")
        return out
    out.update(ok=True, action=action, n=entry["n"], dropped=dropped)
    _log(log, "USAGE_ADD", f"action={action}", f"n={entry['n']}")
    return out


def prune(state: dict, *, now: float,
          log: Callable[..., None] | None = None) -> list[str]:
    """Apply every bound to a state dict IN PLACE; returns the dropped ids.

    Three rules, in order: each action's day counters keep the newest
    DAY_WINDOW days (the window `top()` reads), the ring drops any day older
    than MAX_DAY_SPAN, and the action table keeps the MAX_ACTIONS most
    recently used ids. Each dropped id gets one `USAGE_DROP` line — never a
    value, only the id it already had."""
    dropped: list[str] = []
    cutoff = day_key(float(now) - MAX_DAY_SPAN * 86400)
    days = state.get("days")
    if not isinstance(days, dict):
        days = {}
        state["days"] = days
    actions = state.get("actions")
    if not isinstance(actions, dict):
        actions = {}
        state["actions"] = actions

    for action in list(days):
        per = days.get(action)
        if action not in actions or not isinstance(per, dict):
            days.pop(action, None)
            continue
        kept = {day: _int(count) for day, count in per.items()
                if _day_ok(day) and day >= cutoff}
        for day in sorted(kept)[:-DAY_WINDOW]:
            kept.pop(day, None)
        if kept:
            days[action] = kept
        else:
            days.pop(action, None)

    while len(actions) > MAX_ACTIONS:
        victim = _lru_victim(actions)
        if not victim:
            break
        actions.pop(victim, None)
        days.pop(victim, None)
        dropped.append(victim)
        _log(log, "USAGE_DROP", f"action={victim}", "reason=lru")

    # Car N-C: a shortcut is a TEMPLATE name, not an action id, so dropping
    # an action must not silently drop the shortcut that stands for it — the
    # template may still be reached through another id, and `derive()` (not
    # the LRU ring) owns whether a shortcut survives.
    shortcuts = state.get("shortcuts")
    if not isinstance(shortcuts, list):
        shortcuts = []
    state["shortcuts"] = [s for s in shortcuts
                          if valid_shortcut(s)][:MAX_SHORTCUTS]
    suppressed = state.get("suppressed")
    if not isinstance(suppressed, dict):
        suppressed = {}
    state["suppressed"] = {t: max(0, _int(n)) for t, n in suppressed.items()
                           if valid_shortcut(t)}
    return dropped


def _lru_victim(actions: dict) -> str:
    """The id that goes first: oldest `last`, then lowest count, then name."""
    best = ""
    best_key: tuple | None = None
    for action, entry in actions.items():
        stamp = _num((entry or {}).get("last"))
        key = (stamp, _int((entry or {}).get("n")), str(action))
        if best_key is None or key < best_key:
            best_key, best = key, action
    return best


# ------------------------------------------------------------------- read ---
def top(state: dict, *, days: int = DAY_WINDOW,
        limit: int = 10, now: float | None = None) -> list[dict]:
    """The busiest actions over the last `days` days -> [{"action", "n"}].

    Count descending, ties broken by the most recent use (so "what I did last
    is what I did most" wins over an alphabetical accident). The window is a
    DATE range (today plus the previous `days`-1 Beijing days), not "the last
    N entries on disk": an action used once nine days ago and once today is
    1 use in a 7-day window, not 2. Ids with no use inside the window are not
    ranked at all — a 0 row would be an invented entry, not a habit."""
    window = max(1, min(_int(days) or DAY_WINDOW, MAX_DAY_SPAN))
    stamp = time.time() if now is None else float(now)
    cutoff = day_key(stamp - (window - 1) * 86400)
    size = max(1, _int(limit) or 10)
    rows: list[tuple[dict, float]] = []
    actions = state.get("actions") if isinstance(state, dict) else None
    days_map = state.get("days") if isinstance(state, dict) else None
    if not isinstance(actions, dict):
        return []
    if not isinstance(days_map, dict):
        days_map = {}
    for action in actions:
        if not valid(action):
            continue
        per = days_map.get(action)
        if not isinstance(per, dict):
            continue
        count = sum(_int(c) for day, c in per.items()
                    if isinstance(day, str) and day >= cutoff)
        if count <= 0:
            continue
        rows.append(({"action": action, "n": count},
                     _num((actions.get(action) or {}).get("last"))))
    rows.sort(key=lambda row: (-row[0]["n"], -row[1], row[0]["action"]))
    return [row[0] for row in rows[:size]]


def template_of(action: object) -> str:
    """The shortcut template an action id stands for, or "".

    Pure and total: an id outside the vocabulary, or one no template claims,
    answers "" — there is no fallback template and no fuzzy match, so an
    unclaimed action can never become a menu entry."""
    return TEMPLATE_OF.get(action, "") if isinstance(action, str) else ""


def actions_of(template: object) -> tuple:
    """The closed action ids one template accepts (empty for an unknown one)."""
    return SHORTCUT_TEMPLATES.get(template, ()) if isinstance(template, str) \
        else ()


def valid_shortcut(template: object) -> bool:
    """Is this a legal shortcut? The registry is the whole vocabulary."""
    return isinstance(template, str) and template in SHORTCUT_TEMPLATES


def shortcuts(state: dict) -> list[str]:
    """The TEMPLATE names stored on disk (car N-C writes them)."""
    raw = state.get("shortcuts") if isinstance(state, dict) else None
    if not isinstance(raw, list):
        return []
    return [s for s in raw if valid_shortcut(s)][:MAX_SHORTCUTS]


def updated(state: dict) -> float:
    """The last write's stamp (0.0 = never written)."""
    return _num((state or {}).get("updated")) if isinstance(state, dict) else 0.0


# ----------------------------------------------------------- derivation ---
# Car N-C (design 2.4/2.5): the counter above is turned into SHORTCUTS here.
# `derive()` is a pure function of one state snapshot, one settings block and
# one clock — no path, no disk, no model — so the whole rule (threshold,
# window, ranking, decay, suppression) is testable by calling it twice.
# `sync()` is the ONE writer: it derives and, when the owner allowed the dog
# to create shortcuts, persists the result. Deleting a shortcut goes through
# `suppress()`, which is the owner's own write and always allowed.
def _counts_in_window(state: dict, *, now: float,
                      days: int = DAY_WINDOW) -> dict:
    """{action id: uses inside the window} — the same DATE range `top()`
    ranks, so a number on the card and a count here never disagree."""
    window = max(1, min(_int(days) or DAY_WINDOW, MAX_DAY_SPAN))
    cutoff = day_key(float(now) - (window - 1) * 86400)
    actions = state.get("actions") if isinstance(state, dict) else None
    days_map = state.get("days") if isinstance(state, dict) else None
    if not isinstance(actions, dict):
        return {}
    if not isinstance(days_map, dict):
        return {}
    out: dict = {}
    for action, per in days_map.items():
        if not isinstance(action, str) or not valid(action):
            continue
        if action not in actions or not isinstance(per, dict):
            continue
        count = sum(_int(c) for day, c in per.items()
                    if isinstance(day, str) and day >= cutoff)
        if count > 0:
            out[action] = count
    return out


def template_counts(state: dict, *, now: float) -> dict:
    """{template: uses in the window} for every template with a use.

    MAX over the template's action ids, never the sum: one reach for a
    capability can touch two ids (a typed `/image` runs a turn that calls
    `generate_image`), and counting that reach twice would let a habit exist
    after half as many real ones. A max can only undercount, never invent a
    habit."""
    counts = _counts_in_window(state, now=now)
    out: dict = {}
    for template, actions in SHORTCUT_TEMPLATES.items():
        best = max((counts.get(a, 0) for a in actions), default=0)
        if best > 0:
            out[template] = best
    return out

def template_last(state: dict, *, now: float) -> dict:
    """{template: the most recent use stamp} (missing = never used)."""
    actions = state.get("actions") if isinstance(state, dict) else None
    out: dict = {}
    if not isinstance(actions, dict):
        return out
    for template, ids in SHORTCUT_TEMPLATES.items():
        stamps = [_num((actions.get(a) or {}).get("last")) for a in ids
                  if isinstance(actions.get(a), dict)]
        best = max(stamps, default=0.0)
        if best > 0:
            out[template] = best
    return out


def derive(state: dict, cfg: dict, *, now: float) -> dict:
    """One state snapshot -> the FREQUENT plan. PURE: no I/O, no clock read.

    The four rules, in order (design 2.4 / N7):
      1. DECAY — a stored shortcut whose template has not been used for
         `idle_days` is dropped (and reported with its idle age).
      2. SUPPRESSION — a deleted template stays out until its window count
         doubles the count it had when it was deleted (no add/delete/add).
      3. CANDIDATES — a template whose 7-day count reaches `threshold`.
      4. MEMBERSHIP vs ORDER — `auto_add` decides whether a candidate JOINS
         (off = propose, the file keeps what it has); `auto_rank` decides
         only the ORDER (off = creation order).

    Bounds: at most `max_shortcuts` (0 = never), never more than
    MAX_SHORTCUTS, and every entry is a member of the closed registry."""
    stamp = float(now)
    cfg = cfg if isinstance(cfg, dict) else {}
    limit = _int(cfg.get("max_shortcuts", MAX_SHORTCUTS))
    limit = max(0, min(limit, MAX_SHORTCUTS))
    threshold = max(1, _int(cfg.get("threshold", THRESHOLD_MIN)))
    idle_days = max(IDLE_MIN, _int(cfg.get("idle_days", 30)) or 30)
    auto_add = cfg.get("auto_add") is True
    auto_rank = cfg.get("auto_rank") is not False

    counts = template_counts(state, now=stamp)
    last = template_last(state, now=stamp)
    stored = shortcuts(state)

    # 1. decay
    dropped: list[tuple] = []
    alive: list[str] = []
    for template in stored:
        age = stamp - (last.get(template) or 0.0)
        if age > idle_days * 86400:
            dropped.append((template, int(age // 86400)))
        else:
            alive.append(template)

    # 2. suppression (a delete is honest for as long as the habit has not
    #    doubled; a template that earned its way back clears its marker)
    still: dict = {}
    held: list[tuple] = []
    raw_supp = state.get("suppressed") if isinstance(state, dict) else None
    if isinstance(raw_supp, dict):
        for template, at in raw_supp.items():
            if not valid_shortcut(template):
                continue
            was = max(1, _int(at))
            n = counts.get(template, 0)
            if n >= 2 * was:
                continue                      # the habit doubled: allowed back
            still[template] = was
            if n > 0:
                held.append((template, n))
    alive = [t for t in alive if t not in still]

    # 3. candidates
    candidates = [t for t, n in counts.items()
                  if n >= threshold and t not in still]
    rank = lambda t: (-counts.get(t, 0), -last.get(t, 0.0), t)  # noqa: E731
    if auto_add:
        fresh = sorted((t for t in candidates if t not in alive), key=rank)
        # `auto_rank` off = creation order: what is already on disk keeps its
        # position and a new shortcut is appended after it.
        ordered = sorted(alive + fresh, key=rank) if auto_rank else alive + fresh
        plan = ordered[:limit]
        added = [t for t in plan if t not in alive]
    else:
        # propose, never act: the file keeps what it has (usually nothing)
        plan = alive[:limit]
        added = []

    proposals = [{"template": t, "n": counts.get(t, 0)}
                 for t in sorted((t for t in candidates if t not in plan),
                                 key=rank)[:PROPOSALS_MAX]]
    return {
        "auto_add": auto_add,
        "auto_rank": auto_rank,
        "threshold": threshold,
        "max_shortcuts": limit,
        "idle_days": idle_days,
        "counts": {t: counts.get(t, 0) for t in plan},
        "shortcuts": plan,
        "proposals": proposals,
        "suppressed": still,
        "dropped": dropped,
        "added": added,
        "held": held,
        # the surface gate (design N12): no acting switch, no FREQUENT row
        "enabled": auto_add and bool(plan),
    }


def sync(state_dir: str | Path, cfg: dict, *, now: float,
         log: Callable[..., None] | None = None) -> dict:
    """Derive from the file and persist it — the ONE derivation writer.

    Writes ONLY when the owner turned `auto_add` on (and `record` has not
    been switched off): with the shipped defaults this whole function is a
    read, so the console can render the proposal list without ever creating
    the thing it proposes. Every transition is one action-id-only log line
    (`MENU_SHORTCUT add|drop|hold`, `MENU_PROPOSE`) — never content."""
    state, err = load_state(state_dir)
    if err:
        _log(log, "USAGE_ERR", f"err={err}")
    plan = derive(state, cfg, now=now)
    for template, idle in plan["dropped"]:
        _log(log, "MENU_SHORTCUT", f"drop={template}", f"idle={idle}d")
    for template, n in plan["held"]:
        _log(log, "MENU_SHORTCUT", f"hold={template}", f"n={n}")
    for slot, template in enumerate(plan["added"], 1):
        _log(log, "MENU_SHORTCUT", f"add={template}", f"slot={slot}",
             f"n={plan['counts'].get(template, 0)}")
    if not plan["auto_add"] and plan["proposals"]:
        _log(log, "MENU_PROPOSE", f"n={len(plan['proposals'])}",
             f"top={plan['proposals'][0]['template']}")
    plan["written"] = False
    record_on = cfg.get("record") is not False if isinstance(cfg, dict) else True
    if plan["auto_add"] and record_on and (
            list(state.get("shortcuts") or []) != list(plan["shortcuts"])
            or dict(state.get("suppressed") or {})
            != dict(plan["suppressed"])):
        state["shortcuts"] = list(plan["shortcuts"])
        state["suppressed"] = dict(plan["suppressed"])
        plan["written"] = bool(save_state(state_dir, state))
        if not plan["written"]:
            _log(log, "USAGE_ERR", "err=write")
    return plan


def suppress(state_dir: str | Path, template: object, *, now: float,
             log: Callable[..., None] | None = None) -> dict:
    """Forget one shortcut (the console's DELETE) and remember that it was.

    The marker is the window count at deletion time; `derive()` refuses the
    template until its count doubles (decision N7), so a delete cannot become
    an add/delete/add loop. Idempotent: deleting an absent shortcut stores
    the same marker and answers ok. An unknown template is refused with one
    `USAGE_ERR` and ZERO writes (closed vocabulary, decision N4)."""
    out = {"ok": False, "template": "", "n": 0, "error": ""}
    if not valid_shortcut(template):
        out["error"] = "vocabulary"
        _log(log, "USAGE_ERR", "err=vocabulary")
        return out
    state, err = load_state(state_dir)
    if err:
        _log(log, "USAGE_ERR", f"err={err}")
    n = max(0, template_counts(state, now=now).get(template, 0))
    state["shortcuts"] = [t for t in shortcuts(state) if t != template]
    suppressed = state.get("suppressed")
    if not isinstance(suppressed, dict):
        suppressed = {}
    suppressed[template] = n
    state["suppressed"] = suppressed
    state["updated"] = float(now)
    if not save_state(state_dir, state):
        out["error"] = "write"
        _log(log, "USAGE_ERR", "err=write")
        return out
    out.update(ok=True, template=template, n=n)
    _log(log, "MENU_SHORTCUT", f"hold={template}", f"n={n}")
    return out


def clear(state_dir: str | Path) -> dict:
    """Delete the whole history (the console's CLEAR HISTORY).

    Deleting the file IS the reset (design N12): no tombstone, no half-empty
    document. Returns {"ok", "removed"} where `removed` counts the action ids
    that were on disk, so the surface can say what it dropped."""
    state, err = load_state(state_dir)
    removed = len(state.get("actions") or {})
    path = state_path(state_dir)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return {"ok": False, "removed": 0, "error": err or "write"}
    try:
        path.with_name(path.name + ".part").unlink()
    except OSError:
        pass
    return {"ok": True, "removed": removed, "error": err}


# ----------------------------------------------------------------- helpers --
def _log(log: Callable[..., None] | None, event: str, *fields: str) -> None:
    if log is None:
        return
    try:
        log(event, *fields)
    except Exception:  # noqa: BLE001 — the log is never the reason to stop
        pass


def _day_ok(value: str) -> bool:
    if not isinstance(value, str) or len(value) != 10:
        return False
    if value[4] != "-" or value[7] != "-":
        return False
    return value[:4].isdigit() and value[5:7].isdigit() \
        and value[8:].isdigit()


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and value.is_integer():
        return int(value)
    return 0


def _num(value: object) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)) and value == value:
        return float(value)
    return 0.0
