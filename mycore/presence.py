"""mycore.presence — the companion's one derived state (car A-6).

Design authority: docs/design/novice_pet_experience_design.md section 1.

The console shows ONE state for the dog: is it thinking right now, is it
watching something, does it still need a brain, has it ever spoken here, or
is it simply awake. That state is DERIVED from facts the kernel already
holds (a turn in flight, a running mission, armed watch targets, cron jobs,
whether a model is configured, how long ago the last turn was). It is never
random, never advanced by a timer, and never inferred from a mood.

Contracts (asserted by mycore/tests/run.py `presence:` lane):

* PURE. `derive()` takes a plain dict and returns a plain dict — no file,
  no clock, no environment, no network. The caller gathers facts; this
  module only decides.
* TOTAL. Every input shape resolves to one of `STATES`. A missing or
  malformed fact is normalised to its honest neutral (0, False or None) and
  a `None` never becomes a claim: an unknown brain reads as NOT ready rather
  than as capability we could not confirm, the same conservative reading
  `web/server.py::_service_turn_working` already applies to an unknown log.
* PRESENCE ONLY. The output carries a state name, a short reason name and
  the normalised facts it was given — counters, booleans and one age. It can
  never carry a path, a URL, a chat id, a message, or a credential, because
  the module is not given any.

English-only source (repo i18n policy); the words a user reads live in the
locale packs under `pres.*`.
"""
from __future__ import annotations

# Ordered by precedence, most truthful claim first. `derive` returns exactly
# one of these names; the frontend maps each to a pack key.
STATES = ("thinking", "watching", "waiting", "asleep", "awake")

FACT_KEYS = ("console_turns", "service_turn", "mission_running",
             "watch_targets", "jobs", "brain", "channel", "last_turn_age_s")

REASONS = ("turn", "mission", "watch", "jobs", "brain", "never-spoke",
           "idle")


def _count(value: object) -> int:
    """A non-negative int, or 0. Bools are NOT counts (True is not 1 here)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(0, n)


def _flag(value: object) -> bool | None:
    """True/False stay; anything else is unknown (None), never falsy-guessed."""
    return value if isinstance(value, bool) else None


def _age(value: object) -> float | None:
    """A non-negative age in seconds, or None (unknown)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    age = float(value)
    if age != age or age < 0:          # NaN or a clock that went backwards
        return None
    return round(age, 1)


def normalize(facts: object) -> dict:
    """Every fact, with unknown shapes replaced by their neutral value."""
    raw = facts if isinstance(facts, dict) else {}
    return {
        "console_turns": _count(raw.get("console_turns")),
        "service_turn": bool(_flag(raw.get("service_turn"))),
        "mission_running": bool(_flag(raw.get("mission_running"))),
        "watch_targets": _count(raw.get("watch_targets")),
        "jobs": _count(raw.get("jobs")),
        "brain": _flag(raw.get("brain")),
        "channel": _flag(raw.get("channel")),
        "last_turn_age_s": _age(raw.get("last_turn_age_s")),
    }


def derive(facts: object) -> dict:
    """The one state this fact set supports, plus the fact that decided it.

    Precedence (doc §1): a turn in flight > real watching work > waiting for
    a brain > never-spoken > awake. `watching` deliberately outranks
    `waiting`: a keyless install really does watch pages and run reminders,
    so "I cannot talk yet, but I am already working" is the honest answer.
    """
    f = normalize(facts)
    if f["console_turns"] > 0 or f["service_turn"]:
        state, reason = "thinking", "turn"
    elif f["mission_running"]:
        state, reason = "watching", "mission"
    elif f["watch_targets"] > 0:
        state, reason = "watching", "watch"
    elif f["jobs"] > 0:
        state, reason = "watching", "jobs"
    elif f["brain"] is not True:
        state, reason = "waiting", "brain"
    elif f["last_turn_age_s"] is None:
        state, reason = "asleep", "never-spoke"
    else:
        state, reason = "awake", "idle"
    return {"state": state, "reason": reason, "facts": f}
