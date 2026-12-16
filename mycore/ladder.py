"""mycore.ladder — the same task, the most predictable means first (car V-1).

Source of the requirement: the prior art survey's V-1 row (owner-only vault,
`docs/research/violoop_competitive_survey.md` — not shipped). It named the
thing this product did not have: one task ("open the settings window", "export
the invoices") was attempted by whatever the model felt like that day, every
attempt cost a model call, and nothing remembered that a means had already
worked.

This module is the DECISION half of the fix, and it is deliberately tiny:

    the ladder  orders the means by how much of the machine they assume:
                a script or an API call is exact, a keyboard shortcut is
                almost exact, the accessibility tree is a description of the
                screen, and a click on a pixel is a guess about a picture.
    the ledger  counts, per task and per step, how often the step worked;
    the memory  keeps the step that worked for THIS task, so the second run
                of the same task costs no model call at all.

Contracts (asserted by `mycore/tests/run.py` `ladder:` lane):

* PURE POLICY. Every function that decides takes a decoded document and
  returns a plain dict or a new document: no clock (the caller passes `now`),
  no file, no network, no locale. The caller gathers the facts.
* HONEST STEPS. A step is available only if THIS build ships an executor for
  it. `TIER_SPECS` states that once, as data: `script` is installed (the tools
  already run commands and HTTP calls); `shortcut`, `ax` and `click` have no
  executor here, and each says which piece is missing. A step with no executor
  is reported as BLOCKED with that reason — never as a success rate of zero,
  because "never measured" and "measured and failed" are different sentences.
* NEVER GUESS. A task's remembered step is used only while it has a live
  streak (a success since its last failure). One failure drops the streak to
  zero, which sends the next attempt back through a model call rather than
  repeating a step that just failed. The measurement is never deleted, so the
  history stays readable.
* BOUNDED LEDGER. `MAX_TASKS` tasks (oldest by `last` is pruned), a fixed
  counter per tier, at most `MAX_REASONS` distinct failure reasons per tier.
  A ledger a machine has to carry is a ledger that must not grow without end.
* NO EXECUTOR, NO PROMISE. Nothing here presses a key, moves a pointer or
  reads a screen. `plan()` answers which step a caller should take and
  `record()` writes down what happened; the caller performs the step through
  whatever it already owns. Screen control is car V-7 (after the approval
  broker, car V-2, and off by default) — this module states that as a blocked
  step instead of pretending the button is lit.

English-only source (repo i18n policy); the words a person reads live in the
locale packs under `ladder.*`.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile state seam)

LADDER_FILE = "action_ladder.json"
STATE_VERSION = 1

# The ladder, most predictable first. The order is an ORDER OF ASSUMPTION, not
# a measurement: a script assumes the machine's own interfaces, a click
# assumes that a picture still looks the way it looked. Nothing in this tuple
# may be reordered to make a measurement look better.
TIERS: tuple[str, ...] = ("script", "shortcut", "ax", "click")

# What this BUILD can actually do, stated once as data. `blocked` is a locale-
# free code the console maps to its own sentence (`ladder.blocked.*`), so an
# English reason never leaks into a Chinese page.
TIER_SPECS: dict[str, dict] = {
    "script": {
        "installed": True,
        "probe": "a command or an endpoint this build can already reach",
        "act": "run that command or HTTP call with the existing tools",
    },
    "shortcut": {
        "installed": False,
        "blocked": "keys",
        "probe": "a keyboard injector",
        "act": "press the application's own shortcut",
    },
    "ax": {
        "installed": False,
        "blocked": "ax",
        "probe": "an accessibility driver (macOS AX / Windows UIA)",
        "act": "operate the element the accessibility tree names",
    },
    "click": {
        "installed": False,
        "blocked": "screen",
        "probe": "screen capture and pointer injection (car V-7)",
        "act": "look at the screen and click a pixel",
    },
}

LADDER_DEFAULTS: dict = {"enabled": True}
LADDER_KEYS: tuple[str, ...] = tuple(LADDER_DEFAULTS)

MAX_TASKS = 64               # tasks kept; the oldest by `last` is dropped
MAX_REASONS = 4              # distinct failure reasons kept per tier
TASK_MAX_CHARS = 60
REASON_MAX_CHARS = 40
SUMMARY_TASKS = 8            # rows the console read face carries
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
SLUG_RE = re.compile(r"[^a-z0-9]+")
REASON_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


# --------------------------------------------------------------- settings ---
def settings_block(raw: object) -> tuple[dict, str]:
    """The settings `ladder` block -> (clean block, parse error text).

    Absent or malformed answers the shipped defaults (the ladder is ON: it
    costs nothing until a caller asks it a question). An unknown key is a
    refusal, never silently dropped — a typo must not look like a working
    switch."""
    if raw is None:
        return dict(LADDER_DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(LADDER_DEFAULTS), "ladder must be an object"
    unknown = sorted(set(raw) - set(LADDER_KEYS))
    if unknown:
        return dict(LADDER_DEFAULTS), "unknown ladder key: " + ", ".join(unknown)
    clean = dict(LADDER_DEFAULTS)
    if "enabled" in raw:
        if not isinstance(raw["enabled"], bool):
            return dict(LADDER_DEFAULTS), "ladder.enabled must be true|false"
        clean["enabled"] = raw["enabled"]
    return clean, ""


def live_settings(repo: Path | None = None) -> tuple[dict, str]:
    """The block as this machine stores it. An unreadable settings file is an
    error string, never a crash: a read face must answer something."""
    try:
        doc = json.loads(pp.settings_path(repo or REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(LADDER_DEFAULTS), "unreadable settings"
    raw = doc.get("ladder") if isinstance(doc, dict) else None
    return settings_block(raw)


# ------------------------------------------------------------------ task ----
def task_key(text: object) -> str | None:
    """A task NAME -> its key in the ledger, or None.

    The key is the task's name and nothing else: lower-case, every run of
    anything that is not a letter or a digit folded to one dash, bounded to
    `TASK_MAX_CHARS`. Same words in, same key out — that is the whole memory
    mechanism. Different words for the same job are a DIFFERENT task, which is
    the honest limit of a name: this module does not guess that two sentences
    mean the same thing."""
    if not isinstance(text, str):
        return None
    slug = SLUG_RE.sub("-", text.strip().lower()).strip("-")
    if not slug:
        return None
    return slug[:TASK_MAX_CHARS].strip("-") or None


def _int(value: object, lo: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return lo
    try:
        return max(lo, int(value))
    except (TypeError, ValueError, OverflowError):
        return lo


def _num(value: object) -> float | None:
    """A finite number, or None. Bools are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        val = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if val != val or val in (float("inf"), float("-inf")):
        return None
    return val


def _counter() -> dict:
    return {"tries": 0, "ok": 0, "last_ok": None, "last_fail": None,
            "reasons": {}}


def _clean_counter(raw: object) -> dict:
    out = _counter()
    if not isinstance(raw, dict):
        return out
    out["tries"] = _int(raw.get("tries"))
    out["ok"] = min(_int(raw.get("ok")), out["tries"])
    for field in ("last_ok", "last_fail"):
        val = _num(raw.get(field))
        out[field] = val
    reasons = raw.get("reasons")
    if isinstance(reasons, dict):
        kept = [(k, _int(v)) for k, v in reasons.items()
                if isinstance(k, str) and REASON_RE.match(k) and _int(v) > 0]
        kept.sort(key=lambda kv: kv[1], reverse=True)
        out["reasons"] = {k: v for k, v in kept[:MAX_REASONS]}
    return out


def rate(counter: dict | None) -> float | None:
    """Success rate as 0..1, or None when nothing has been measured yet.

    None is not zero: an untried step is not a failed step, and a surface that
    prints `0%` for "we never tried" is telling the reader something untrue."""
    if not isinstance(counter, dict):
        return None
    tries = _int(counter.get("tries"))
    if tries <= 0:
        return None
    return round(min(_int(counter.get("ok")), tries) / tries, 2)


# ---------------------------------------------------------------- ledger ----
def empty() -> dict:
    return {"v": STATE_VERSION, "tasks": {}}


def normalise(doc: object) -> dict:
    """A decoded file (or anything else) -> a document this module can trust.

    Unknown keys, malformed counters, an illegal tier name, a route pointing
    at a tier that does not exist and an unbounded task map are all DROPPED
    rather than repaired by guesswork: the ledger is bookkeeping, and losing
    one unreadable row is better than inventing one."""
    out = empty()
    if not isinstance(doc, dict):
        return out
    tasks = doc.get("tasks")
    if not isinstance(tasks, dict):
        return out
    kept: list[tuple[str, dict]] = []
    for key, raw in tasks.items():
        if not isinstance(key, str) or not KEY_RE.match(key):
            continue
        if not isinstance(raw, dict):
            continue
        row: dict = {"first": _num(raw.get("first")) or 0.0,
                     "last": _num(raw.get("last")) or 0.0,
                     "reused": _int(raw.get("reused")),
                     "route": None, "tiers": {}}
        tiers = raw.get("tiers")
        if isinstance(tiers, dict):
            for tier in TIERS:
                if isinstance(tiers.get(tier), dict):
                    row["tiers"][tier] = _clean_counter(tiers[tier])
        route = raw.get("route")
        if isinstance(route, dict) and route.get("tier") in TIERS:
            row["route"] = {"tier": route["tier"],
                            "streak": _int(route.get("streak")),
                            "since": _num(route.get("since")) or 0.0,
                            "last_fail": _num(route.get("last_fail"))}
        kept.append((key, row))
    kept.sort(key=lambda kv: kv[1]["last"])
    for key, row in kept[-MAX_TASKS:]:
        out["tasks"][key] = row
    return out


def load(state_dir: str | Path | None = None) -> dict:
    """The ledger on this machine. A missing, unreadable or corrupt file is an
    empty ledger — never an exception into a turn."""
    try:
        raw = json.loads(store_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty()
    return normalise(raw)


def save(doc: dict, state_dir: str | Path | None = None) -> bool:
    """Atomic replace (tmp + rename). A failure answers False, never raises:
    a bookkeeping file must not break a turn."""
    path = store_path(state_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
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
    return state_root(state_dir) / LADDER_FILE


# ------------------------------------------------------------ observation ---
def observe(doc: dict, task: object, tier: object, ok: object, *,
            reason: object = None, now: float | None = None) -> tuple[dict, dict]:
    """Record ONE attempt: (new document, the row summary).

    A success sets the remembered step and raises its streak; a failure drops
    the streak to zero (so the next plan asks again) while keeping every
    counter it already had. Three things are refused instead of written: an
    illegal tier (including a step this build has no executor for — nobody can
    report the outcome of a step that never ran here), a nameless task, and a
    non-boolean outcome. A refusal changes nothing and names itself, so a
    caller with a typo learns that nothing happened."""
    stamp = float(now if now is not None else time.time())
    key = task_key(task)
    if key is None:
        return normalise(doc), {"refused": "bad-task"}
    if tier not in TIERS:
        return normalise(doc), {"refused": "bad-tier"}
    if not TIER_SPECS[tier]["installed"]:
        return normalise(doc), {"refused": "no-executor"}
    if not isinstance(ok, bool):
        return normalise(doc), {"refused": "bad-outcome"}
    out = normalise(doc)
    row = out["tasks"].get(key)
    if row is None:
        row = {"first": stamp, "last": stamp, "reused": 0, "route": None,
               "tiers": {}}
        out["tasks"][key] = row
    counter = row["tiers"].setdefault(tier, _counter())
    counter["tries"] += 1
    row["last"] = stamp
    if ok:
        counter["ok"] += 1
        counter["last_ok"] = stamp
        route = row.get("route")
        if isinstance(route, dict) and route.get("tier") == tier:
            route["streak"] = _int(route.get("streak")) + 1
        else:
            row["route"] = {"tier": tier, "streak": 1, "since": stamp,
                            "last_fail": None}
    else:
        counter["last_fail"] = stamp
        code = _reason_code(reason)
        if code is not None:
            reasons = counter.setdefault("reasons", {})
            if code in reasons:
                reasons[code] = _int(reasons[code]) + 1
            elif len(reasons) < MAX_REASONS:
                reasons[code] = 1
        route = row.get("route")
        if isinstance(route, dict) and route.get("tier") == tier:
            route["streak"] = 0
            route["last_fail"] = stamp
    out = normalise(out)          # bounds + trims, one place only
    row = out["tasks"].get(key, row)
    return out, _row_facts(key, row)


def _reason_code(reason: object) -> str | None:
    """A failure reason -> a short machine word (`timeout`, `not-found`).

    Free text is dropped rather than stored: a reason field that fills with a
    sentence becomes a second, unreadable ledger."""
    if not isinstance(reason, str):
        return None
    raw = reason.strip().lower()
    # A word or two, never a sentence and never a truncated one: cutting free
    # text at a character count produces a word nobody wrote ("it-blew-up-
    # while-i-was-reading-the-whole"), which is worse than storing nothing.
    if not raw or len(raw) > REASON_MAX_CHARS or len(raw.split()) > 3:
        return None
    slug = SLUG_RE.sub("-", raw).strip("-")
    return slug if REASON_RE.match(slug) else None


def _row_facts(key: str, row: dict) -> dict:
    route = row.get("route") or {}
    tier = route.get("tier")
    counter = (row.get("tiers") or {}).get(tier) if tier else None
    return {"task": key,
            "tier": tier,
            "streak": _int(route.get("streak")) if tier else 0,
            "tries": _int((counter or {}).get("tries")),
            "ok": _int((counter or {}).get("ok")),
            "rate": rate(counter),
            "reused": _int(row.get("reused"))}


def mark_recall(doc: dict, task: object, *,
                now: float | None = None) -> tuple[dict, dict]:
    """One remembered step was used instead of asking the model (pure).

    The counter is per TASK, not per step, so switching the step later never
    loses the fact that this machine has saved real calls on this job."""
    stamp = float(now if now is not None else time.time())
    key = task_key(task)
    if key is None:
        return normalise(doc), {}
    out = normalise(doc)
    row = out["tasks"].get(key)
    if row is None:
        return out, {}
    row["reused"] = _int(row.get("reused")) + 1
    row["last"] = stamp
    out = normalise(out)
    return out, _row_facts(key, out["tasks"].get(key, row))


def forget(doc: dict, task: object) -> tuple[dict, bool]:
    """Forget one task (new document, whether anything was there). The
    memory is a convenience; the owner must be able to take it back."""
    out = normalise(doc)
    key = task_key(task)
    if key is None or key not in out["tasks"]:
        return out, False
    out["tasks"].pop(key, None)
    return out, True


# ------------------------------------------------------------------- plan ---
def plan(doc: dict, task: object, *,
         tiers: tuple[str, ...] | None = None) -> dict:
    """Which step a caller should take for this task, and why (pure).

    Answers the same shape whether or not anything is known yet:

        {"task", "tier", "verdict", "why", "model_calls", "steps"}
        verdict: "use"  — remembered for this task, no model call needed
                 "try"  — the first installed step; the caller still reasons
                 "none" — nothing in this build can do it
        why:     "remembered" | "first-installed" | "nothing-installed"

    `steps` carries the whole ladder so the caller can see why a step was NOT
    chosen; blocked steps carry the missing piece as a code, never a rate."""
    key = task_key(task)
    row = (normalise(doc)["tasks"].get(key) if key else None) or {}
    counters = row.get("tiers") or {}
    route = row.get("route") or {}
    order = tuple(tiers) if tiers else TIERS
    steps: list[dict] = []
    chosen: str | None = None
    remembered = False
    for tier in order:
        spec = TIER_SPECS.get(tier)
        if not spec:
            continue
        counter = counters.get(tier)
        step = {"tier": tier, "installed": bool(spec["installed"]),
                "tries": _int((counter or {}).get("tries")),
                "ok": _int((counter or {}).get("ok")),
                "rate": rate(counter)}
        if not spec["installed"]:
            step["verdict"] = "blocked"
            step["blocked"] = spec.get("blocked", "")
        elif route.get("tier") == tier and _int(route.get("streak")) >= 1:
            step["verdict"] = "use"
            remembered = True
            chosen = chosen or tier
        elif step["tries"] and not step["ok"]:
            # measured and it never worked: still a candidate, but the caller
            # should know it before spending the same model call again
            step["verdict"] = "try"
            step["note"] = "failed-before"
        else:
            step["verdict"] = "try"
        if chosen is None and step["verdict"] == "try":
            chosen = tier
        steps.append(step)
    if remembered:
        why = "remembered"
    elif chosen:
        why = "first-installed"
    else:
        why = "nothing-installed"
    return {"task": key, "tier": chosen,
            "verdict": ("use" if remembered else ("try" if chosen else "none")),
            "why": why,
            "model_calls": 0 if remembered else 1,
            "steps": steps}


# ---------------------------------------------------------------- read face -
def tier_report(doc: dict) -> list[dict]:
    """Per-step totals across every task (what the console's ladder rows show).

    `rate` is None when nothing has been measured, and an uninstalled step
    carries its blocked code — the console decides the words."""
    out: list[dict] = []
    rows = normalise(doc)["tasks"]
    for tier in TIERS:
        spec = TIER_SPECS[tier]
        tries = ok = 0
        for row in rows.values():
            counter = (row.get("tiers") or {}).get(tier) or {}
            tries += _int(counter.get("tries"))
            ok += _int(counter.get("ok"))
        item = {"tier": tier, "installed": bool(spec["installed"]),
                "tries": tries, "ok": ok,
                "rate": (round(min(ok, tries) / tries, 2) if tries else None)}
        if not spec["installed"]:
            item["blocked"] = spec.get("blocked", "")
        out.append(item)
    return out


def summary(doc: dict) -> dict:
    """The console's read model: counts, the four steps, the kept tasks.

    No paths, no environment, no free text — task names and numbers only."""
    clean = normalise(doc)
    rows = clean["tasks"]
    top: list[dict] = []
    for key, row in rows.items():
        facts = _row_facts(key, row)
        facts["last"] = int(row.get("last") or 0)
        top.append(facts)
    top.sort(key=lambda r: (r["last"], r["reused"]), reverse=True)
    return {"tasks": len(rows),
            "reused": sum(_int(r.get("reused")) for r in rows.values()),
            "tiers": tier_report(clean),
            "top": [{k: v for k, v in r.items() if k not in ("last",)}
                    for r in top[:SUMMARY_TASKS]]}


def export_rows(doc: dict) -> list[dict]:
    """Every task with its numbers, newest first — the shape a later car will
    sign as a skill. Deliberately plain data: a caller decides the file."""
    clean = normalise(doc)
    rows = [dict(_row_facts(key, row), first=row.get("first"),
                 last=row.get("last"),
                 tiers={t: dict(c) for t, c in row["tiers"].items()})
            for key, row in clean["tasks"].items()]
    rows.sort(key=lambda r: r["last"] or 0, reverse=True)
    return rows
