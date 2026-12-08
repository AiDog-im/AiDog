"""mycore.proactive — the one budget and quiet window for unprompted speech.

Design authority: docs/design/proactive_service_design.md (car A-3).

Two classes of outbound message exist in this product, and conflating them
would be a bug:

  observation lanes    the product noticed something and says so: SENSE
                       findings, the owner-profile push, outer-search rows
                       and the (future) daily check-in. BUDGETED.
  commissioned lanes   the owner asked for the message: a cron job, a
                       mission report, a pipeline draft, the staged release
                       notice, the deploy watchdog. NEVER budgeted — a
                       "do not annoy me" cap must not eat a reminder the
                       owner scheduled.

This module owns the budget half for the OBSERVATION class only, and it is a
CONSTRAINT, not a message generator: it answers "may this window speak?" and
counts what was spoken. Content, the finding store and the delivery chain
stay where they already are (`mycore.sniff` + `service._origin_deliver`) —
no second delivery path exists here, no model client, no transport.

Contracts (asserted by mycore/tests/run.py `proactive:` lane):

* MARK-FIRST SPEND. `spend()` writes the new counter BEFORE the caller
  treats the message as sent-and-counted; a crash loses one slot, never
  double-spends one (the cron/mission philosophy).
* FAIL-CLOSED ON THE BUDGET, FAIL-OPEN ON THE MESSAGE. A corrupt state file
  or a malformed block never blocks speech: the defaults are generous and a
  read failure resets the counter. Only a *reached* cap holds a message.
* NO CONTENT. The state file carries a day key, counters, timestamps, a lane
  name and the daily check-in's own day mark (`checkin_day`, car P-C). Never
  a finding, a keyword, a path or a credential.
* DECAY IS THE ANTI-ANNOYANCE CORE. Three consecutive unacknowledged
  proactive messages halve today's cap; six remove it. The owner's next
  inbound message (any channel) resets the streak.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import sniff  # noqa: E402  (the shared quiet-window grammar)

STATE_DIR = "proactive"
STATE_FILE = "budget.json"
DAY_SECONDS = 86400
BEIJING_OFFSET = 8 * 3600          # fixed +08:00, no DST (cron/mission parity)

CONFIG_KEYS = frozenset({"enabled", "quiet_hours", "daily_cap",
                         "min_interval_s", "mode", "checkin_at",
                         "tags", "mute_tags", "channel"})
MODES = ("digest", "chatty")
CHANNELS = ("tg",)
TAG_ACTIONS = ("more", "mute")
MAX_TAGS = 64
MAX_TAG_CHARS = 32
MAX_STATE_BYTES = 64_000
MAX_DAILY_CAP = 96
MAX_MIN_INTERVAL = 86400
HALF_AT_UNACKED = 3                # streak that halves the cap
SILENT_AT_UNACKED = 6              # streak that removes it

DEFAULT_SETTINGS: dict = {
    # FEATURE switch — the lanes this car ADDS (daily check-in), never the
    # lanes that already ship. `false` means the dog does not open a
    # conversation on its own; the budget below still applies.
    "enabled": False,
    # "" = per-lane windows only (today's behaviour). A set window is
    # UNIONed with every lane's own window, so it can only reduce speech.
    "quiet_hours": "",
    # CONSTRAINT defaults are deliberately generous: they bound the worst
    # case without changing what a normal install already receives.
    "daily_cap": 12,
    # 0 = off. The daily cap is the real guard; an interval on top would
    # delay a legitimate second finding batch, so it ships disabled and is
    # there for an owner who wants a harder floor.
    "min_interval_s": 0,
    "mode": "digest",
    "checkin_at": "",
    "tags": [],
    "mute_tags": [],
    "channel": "tg",
}


class ProactiveError(RuntimeError):
    """Chat-safe failure: a field name and the expected shape, never a value."""


# ------------------------------------------------------------------ grammar --
def parse_config(block: object) -> dict:
    """Parse settings `mycore.proactive` (first error, shape only).

    An absent block (None) returns the shipped defaults. The console write
    gate calls this with `strict=True` semantics — it raises — while the
    runtime legs call `safe_config`, which degrades to the defaults and
    reports one line, so a hand-edited file never silences the product.
    """
    if block is None:
        return dict(DEFAULT_SETTINGS)
    if not isinstance(block, dict):
        raise ProactiveError("mycore.proactive must be an object")
    unknown = _first_unknown(block)
    if unknown:
        raise ProactiveError(f"mycore.proactive: unknown field '{unknown}'")
    out = dict(DEFAULT_SETTINGS)

    if "enabled" in block:
        if not isinstance(block["enabled"], bool):
            raise ProactiveError("mycore.proactive.enabled must be true/false")
        out["enabled"] = block["enabled"]

    quiet = block.get("quiet_hours", out["quiet_hours"])
    if not isinstance(quiet, str):
        raise ProactiveError(
            'mycore.proactive.quiet_hours must be "" or a HH:MM-HH:MM window')
    out["quiet_hours"] = quiet           # a malformed window is OFF, never a
    #                                      raise: a typo must not go silent
    #                                      on the whole product (sniff parity).

    cap = block.get("daily_cap", out["daily_cap"])
    if isinstance(cap, bool) or not isinstance(cap, int) \
            or not 1 <= cap <= MAX_DAILY_CAP:
        raise ProactiveError(
            f"mycore.proactive.daily_cap must be an integer in 1..{MAX_DAILY_CAP}")
    out["daily_cap"] = cap

    gap = block.get("min_interval_s", out["min_interval_s"])
    if isinstance(gap, bool) or not isinstance(gap, int) \
            or not 0 <= gap <= MAX_MIN_INTERVAL:
        raise ProactiveError(
            "mycore.proactive.min_interval_s must be an integer in "
            f"0..{MAX_MIN_INTERVAL}")
    out["min_interval_s"] = gap

    mode = block.get("mode", out["mode"])
    if mode not in MODES:
        raise ProactiveError(
            "mycore.proactive.mode must be one of: " + "|".join(MODES))
    out["mode"] = mode

    checkin = block.get("checkin_at", out["checkin_at"])
    if not isinstance(checkin, str) or not _is_hhmm(checkin):
        raise ProactiveError(
            'mycore.proactive.checkin_at must be "" or HH:MM')
    out["checkin_at"] = checkin

    for field in ("tags", "mute_tags"):
        val = block.get(field, out[field])
        out[field] = _parse_tags(field, val)

    channel = block.get("channel", out["channel"])
    if channel not in CHANNELS:
        raise ProactiveError(
            "mycore.proactive.channel must be one of: " + "|".join(CHANNELS))
    out["channel"] = channel
    return out


def safe_config(block: object) -> tuple[dict, str]:
    """Runtime read: (config, error). A malformed block never blocks speech —
    the constraints degrade to the shipped defaults and the error is one
    line the caller logs. This is the ONLY lenient entry point."""
    try:
        return parse_config(block), ""
    except ProactiveError as e:
        return dict(DEFAULT_SETTINGS), str(e)[:160]


def _first_unknown(block: dict) -> str:
    for key in block:
        if key not in CONFIG_KEYS:
            return str(key)[:64]
    return ""


def _is_hhmm(value: str) -> bool:
    if not value:
        return True                       # "" = off
    parts = value.split(":")
    if len(parts) != 2:
        return False
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except (TypeError, ValueError):
        return False
    return 0 <= hour <= 23 and 0 <= minute <= 59 and len(parts[0]) == 2 \
        and len(parts[1]) == 2


def normalize_tag(value: object) -> str:
    """One owner-supplied tag -> its normalized slug; raises ProactiveError.

    A thin wrapper over the ONE grammar (`_parse_tags` / `parse_config`), so
    the console POST, the Telegram callback and a hand-edited file can never
    disagree about what a legal tag is. Nothing here is a second parser."""
    if not isinstance(value, str) or not value.strip():
        raise ProactiveError("tag must be a non-empty string")
    return _parse_tags("mute_tags", [value])[0]


def tag_action(action: object, tag: object, block: object = None) -> dict:
    """The ONE tag rule (design §3.4): MUTE and MORE are mutually exclusive.

    Returns a NEW settings block (safe to hand to a write gate) where

      mute -> `mute_tags += slug` AND `tags -= slug`
      more -> `tags += slug` AND `mute_tags -= slug`

    both deduplicated and keeping the existing order, and every sibling field
    carried over untouched. The slug grammar is `normalize_tag`'s; an unknown
    action is a ProactiveError, never a guess. Who WRITES the block is the
    caller's business: the console persists it through its validated
    whole-document save, the bot through its partition merge — one rule, two
    adapters, no second copy of the rule."""
    if action not in TAG_ACTIONS:
        raise ProactiveError("action must be one of: " + "|".join(TAG_ACTIONS))
    slug = normalize_tag(tag)
    out = dict(parse_config(block))
    target, other = (("mute_tags", "tags") if action == "mute"
                     else ("tags", "mute_tags"))
    # The opposite list always loses the slug: the two controls are mutually
    # exclusive, so a tag is never both allowed and muted.
    out[other] = [t for t in out[other] if t != slug]
    # The target list keeps the slug where it already is, or appends it —
    # dedup and existing order kept, never a reorder.
    if slug not in out[target]:
        out[target] = list(out[target]) + [slug]
    return out


def _parse_tags(field: str, value: object) -> list[str]:
    if not isinstance(value, list):
        raise ProactiveError(f"mycore.proactive.{field} must be a list")
    if len(value) > MAX_TAGS:
        raise ProactiveError(
            f"mycore.proactive.{field} holds at most {MAX_TAGS} tags")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ProactiveError(
                f"mycore.proactive.{field} entries must be strings")
        slug = item.strip()
        if not slug or len(slug) > MAX_TAG_CHARS:
            raise ProactiveError(
                f"mycore.proactive.{field} entries are 1..{MAX_TAG_CHARS} chars")
        if slug.lower() != slug or slug[0] in "-_" \
                or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-"
                       for c in slug):
            raise ProactiveError(
                f"mycore.proactive.{field} entries are slugs "
                "(a-z, 0-9, -, _)")
        if slug not in out:
            out.append(slug)
    return out


# -------------------------------------------------------------- day / text --
def day_key(now: float) -> str:
    """The Beijing calendar day a cap belongs to (cron/mission parity)."""
    shift = time.gmtime(float(now) + BEIJING_OFFSET)
    return time.strftime("%Y-%m-%d", shift)


def is_quiet(window: str, now: float) -> bool:
    """One window, one clock. Reuses the SENSE grammar so the global window
    and a lane's own window answer the same at the same minute."""
    return sniff.quiet_now(window, now)


# -------------------------------------------------------------------- state --
def state_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / STATE_DIR / STATE_FILE


def load_state(state_dir: str | Path) -> dict:
    """Read the counter. A missing OR corrupt file yields a fresh state —
    the budget must never be the reason the dog goes silent."""
    path = state_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return _fresh_state()
    if len(raw) > MAX_STATE_BYTES:
        return _fresh_state()
    try:
        doc = json.loads(raw)
    except ValueError:
        return _fresh_state()
    if not isinstance(doc, dict):
        return _fresh_state()
    return {
        "day": str(doc.get("day") or ""),
        "sent": _num(doc.get("sent")),
        "last_send": _num(doc.get("last_send")),
        "last_inbound": _num(doc.get("last_inbound")),
        "unacked": _num(doc.get("unacked")),
        "lane": str(doc.get("lane") or "")[:32],
        # Car P-C: the Beijing day the daily check-in last ran. A lane mark,
        # not a counter — the budget above still owns the cap, so a check-in
        # is bounded twice (once per day AND once per 24 h of silence).
        "checkin_day": str(doc.get("checkin_day") or "")[:10],
    }


def save_state(state_dir: str | Path, state: dict) -> bool:
    """Atomic write (tmp + os.replace), bounded. False on an OS failure —
    the caller then leaves the message uncounted rather than crashing."""
    path = state_path(state_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        payload = json.dumps({
            "day": str(state.get("day") or ""),
            "sent": _num(state.get("sent")),
            "last_send": round(_num(state.get("last_send")), 3),
            "last_inbound": round(_num(state.get("last_inbound")), 3),
            "unacked": _num(state.get("unacked")),
            "lane": str(state.get("lane") or "")[:32],
            "checkin_day": str(state.get("checkin_day") or "")[:10],
        }, separators=(",", ":"))
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _fresh_state() -> dict:
    # A fresh state is also the day-rollover state `begin()` builds, so the
    # check-in mark (`checkin_day`) resets with the counters: a new Beijing
    # day is eligible again.
    return {"day": "", "sent": 0, "last_send": 0.0, "last_inbound": 0.0,
            "unacked": 0, "lane": "", "checkin_day": ""}


def _num(value: object) -> float | int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)) and value == value:  # not NaN
        return value
    return 0


# --------------------------------------------------------------- the gate ---
def effective_cap(cfg: dict, state: dict) -> int:
    """Today's real cap after decay. Public because the console card must
    show the SAME number the gate enforces (never a second computation)."""
    cap = int(cfg.get("daily_cap") or DEFAULT_SETTINGS["daily_cap"])
    unacked = int(_num(state.get("unacked")))
    if unacked >= SILENT_AT_UNACKED:
        return 0
    if unacked >= HALF_AT_UNACKED:
        return max(1, cap // 2)
    return cap


def check(cfg: dict, state: dict, *, now: float,
          lane: str = "sniff") -> dict:
    """May this window speak?

    Returns {"ok", "reason", "sent", "cap", "gap", "day"}. `reason` is one of
    "" (ok) | "quiet" | "interval" | "cap" | "decay". The caller logs it and
    leaves the batch undelivered — nothing is lost, the next window retries.
    """
    day = day_key(now)
    st = dict(state or _fresh_state())
    if str(st.get("day") or "") != day:
        st = _fresh_state()
        st["unacked"] = int(_num((state or {}).get("unacked")))
        st["day"] = day
    cap = effective_cap(cfg, st)
    out = {"ok": False, "reason": "", "sent": int(_num(st.get("sent"))),
           "cap": cap, "gap": 0, "day": day}

    # The GLOBAL window only. A lane's own window stays where it already
    # lives (sniff.delivery_take / mission's reporter) — the effect is a
    # union without a second parser, and no batch is held twice.
    if is_quiet(str(cfg.get("quiet_hours") or ""), now):
        out["reason"] = "quiet"
        return out
    gap = float(_num(cfg.get("min_interval_s")))
    last = float(_num(st.get("last_send")))
    if gap > 0 and last and float(now) - last < gap:
        out["reason"] = "interval"
        out["gap"] = int(gap - (float(now) - last))
        return out
    if cap <= 0:
        out["reason"] = "decay"
        return out
    if out["sent"] >= cap:
        out["reason"] = "cap"
        return out
    out["ok"] = True
    return out


def begin(state: dict, *, now: float) -> dict:
    """The state a `spend()` will operate on (day rollover applied here too,
    so a caller that skips `check` cannot double-count yesterday's sends)."""
    st = dict(state or _fresh_state())
    day = day_key(now)
    if str(st.get("day") or "") != day:
        st = _fresh_state()
        st["day"] = day
    return st


def spend(state: dict, *, now: float, lane: str = "sniff") -> dict:
    """Count one delivered message. MARK-FIRST: the caller persists the
    returned state before it treats the send as done."""
    st = begin(state, now=now)
    st["day"] = day_key(now)
    st["sent"] = int(_num(st.get("sent"))) + 1
    st["last_send"] = float(now)
    st["unacked"] = int(_num(st.get("unacked"))) + 1
    st["lane"] = str(lane)[:32]
    return st


def note_inbound(state: dict, *, now: float) -> tuple[dict, bool]:
    """The owner spoke: acknowledge the pending proactive message unless it
    arrived after this inbound. Returns (state, acked)."""
    st = dict(state or _fresh_state())
    acked = bool(float(_num(st.get("last_send")))
                 and float(_num(st.get("last_inbound")))
                 < float(_num(st.get("last_send")))
                 and float(now) > float(_num(st.get("last_send"))))
    st["last_inbound"] = float(now)
    if acked:
        st["unacked"] = 0
    return st, acked
