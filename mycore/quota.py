"""mycore.quota — say a budget is nearly gone BEFORE it stops the dog (OPS-2).

The guardrails already refuse a turn when a daily limit is reached, and the
console already draws the rings. What nobody said was "you are at 74%": a
person met the wall, not the warning. This module is that sentence.

Design (owner ruling 2026-12-15: warn at 70%, decide autonomously):

  * ONE threshold, `THRESHOLD = 0.7` — early enough to raise a cap or stop a
    runaway loop, late enough not to nag. Nothing is refused at 70%: the
    limits keep their own `over` meaning and `leash.gate` is untouched.
  * ONE delivery chain. An alert is an ordinary SNIFF finding
    (`source="mycore"`, `rule="budget_near"`), so it lands on the SENSE board
    and travels the delivery path that already has quiet hours, the digest
    cap, PAUSE and mark-first semantics. No second notifier exists here, and
    no model call is made (a classifier for arithmetic would be absurd).
  * ONE finding per band per UTC day per limit: `near` and `over` are
    transitions, not numbers, so climbing 70 -> 75 -> 80% does not repeat the
    same sentence. A new day is a new trigger.
  * `None` is not `0`. A limit that is off, a meter that is inactive and a
    spend that cannot be priced produce NO alert row — never "0% spent".
  * Fail-soft: a read-only state dir loses the alert, never a turn. The check
    is throttled in-process (`ALERT_TTL`) so the per-turn hook costs one file
    read per ten minutes, not one per turn.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from . import leash
from . import sniff

THRESHOLD = 0.7           # the owner's own number
ALERT_TTL = 600.0         # one check per process per ten minutes
SOURCE_ID = "mycore"
RULE_ID = "budget_near"
BANDS = ("near", "over")
_LIMIT_WORDS = {"usd_day": "USD budget", "token_day": "token guard"}

_last = {"at": 0.0}


def band(used, cap) -> str | None:
    """`near` | `over` | None for one half. Pure; `None` when unmeasurable."""
    state, _pct = leash._spent_state(used, cap)
    return state if state in BANDS else None


def pct(used, cap) -> int | None:
    """Whole percent, or None — the same arithmetic the rings print."""
    return leash._spent_state(used, cap)[1]


def alerts(status: dict | None) -> list[dict]:
    """The alert rows a budget read earns, in the order a person would read
    them (money first). Pure: reads nothing, writes nothing."""
    if not isinstance(status, dict):
        return []
    limits = status.get("limits") if isinstance(status.get("limits"), dict) else {}
    out: list[dict] = []
    for key, half in (("usd_day", status.get("usd")),
                      ("token_day", status.get("tokens"))):
        if not isinstance(half, dict):
            continue
        cap = limits.get(key, half.get("limit"))
        used = half.get("used")
        b = band(used, cap)
        if b is None:
            continue
        out.append({"limit": key, "band": b, "used": used, "cap": cap,
                    "pct": pct(used, cap)})
    return out


def sentence(row: dict, day: str) -> str:
    """The one line a person reads. Numbers are the meter's own, and the fix
    is named (raise it in the console) instead of implied."""
    word = _LIMIT_WORDS.get(row["limit"], row["limit"])
    if row["band"] == "over":
        return (f"today's {word} is spent: {_num(row)} — new turns are refused "
                f"until 00:00 UTC. Raise the limit under Settings > Control.")
    return (f"{row['pct']}% of today's {word} is used: {_num(row)} — the dog "
            f"stops at 100% (reset 00:00 UTC). Raise the limit under Settings "
            f"> Control, or let it reset.")


def _num(row: dict) -> str:
    used, cap = row.get("used"), row.get("cap")
    if row["limit"] == "usd_day":
        return f"USD {float(used or 0):.2f} / {float(cap or 0):.2f}"
    return f"{int(used or 0):,} / {int(cap or 0):,} tokens"


def _day(now: float | None) -> str:
    return datetime.fromtimestamp(now if now is not None else time.time(),
                                  timezone.utc).strftime("%Y-%m-%d")


def maybe_alert(settings: dict | None = None, *, now: float | None = None,
                status: dict | None = None, force: bool = False) -> dict:
    """Raise the findings a nearly-spent budget earns. Returns what happened.

    `{"checked": bool, "created": n, "rows": [...]}` — `checked` is False when
    the in-process throttle skipped the work, so a caller (and a test) can see
    the difference between "nothing to say" and "did not look".
    """
    ts = now if now is not None else time.time()
    if not force and ts - _last["at"] < ALERT_TTL:
        return {"checked": False, "created": 0, "rows": []}
    _last["at"] = ts
    try:
        st = status if status is not None else leash.budget_status(settings)
    except Exception as e:  # noqa: BLE001 — an alert is never a turn's problem
        return {"checked": True, "created": 0, "rows": [],
                "error": type(e).__name__}
    rows = alerts(st)
    if not rows:
        return {"checked": True, "created": 0, "rows": []}
    day = _day(ts)
    made: list[dict] = []
    try:
        findings = sniff.load_findings()
    except Exception as e:  # noqa: BLE001
        return {"checked": True, "created": 0, "rows": rows,
                "error": type(e).__name__}
    for row in rows:
        summary = sentence(row, day)
        findings, created = sniff.upsert_finding(
            findings,
            source=SOURCE_ID,
            rule=RULE_ID,
            severity="high" if row["band"] == "over" else "warn",
            summary=summary,
            # the trigger is the TRANSITION (day + limit + band), never the
            # number, so 70 -> 75 -> 80% says one sentence
            trigger=f"{day}|{row['limit']}|{row['band']}",
            payload={"limit": row["limit"], "used": row["used"],
                     "cap": row["cap"], "pct": row["pct"], "day": day},
            now=ts,
        )
        if created:
            made.append({"summary": summary, "band": row["band"],
                         "limit": row["limit"]})
    if made:
        try:
            sniff.save_findings(findings)
        except OSError as e:
            return {"checked": True, "created": 0, "rows": rows,
                    "error": type(e).__name__, "would": made}
    return {"checked": True, "created": len(made), "rows": rows, "made": made}


def read_model(settings: dict | None = None, *, now: float | None = None) -> dict:
    """What a surface may show without writing anything: the threshold, the
    alert rows the CURRENT spend earns, and the day they belong to."""
    try:
        status = leash.budget_status(settings, now=now)
    except Exception as e:  # noqa: BLE001
        return {"threshold": THRESHOLD, "alerts": [], "day": _day(now),
                "error": type(e).__name__}
    return {"threshold": THRESHOLD, "alerts": alerts(status),
            "day": _day(now),
            "pct": {"usd": (status.get("usd") or {}).get("pct"),
                    "tokens": (status.get("tokens") or {}).get("pct")}}
