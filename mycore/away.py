"""mycore.away — nobody is watching, so the result goes to the phone (car V-4).

The prior art survey (`docs/research/violoop_competitive_survey.md`, item V-4)
names one thing this product was missing: a run that finishes while the owner
has walked away from the screen. Today the console writes the answer into a
tab nobody is looking at, and a waiting approval sits on a card nobody sees
until they come back.

This module is the POLICY half of the fix, and it is deliberately tiny:

    the console  decides when a client is here (a beacon, `presence_*`) and
                 publishes one EVENT per finished turn that nobody watched;
    the chat     drains those events on its ordinary poll tick, decides with
    service      `decide()`, speaks through the ONE Telegram sender it already
                 owns, and turns a button press back into the SAME console
                 approval call the console's own card makes.

Contracts (asserted by mycore/tests/run.py `away:` lane):

* TWO WRITERS, TWO FILES. `<state>/away_presence.json` (clients + events) is
  written by the console ONLY; `<state>/away_out.json` (what was pushed, and
  what a press decided) is written by the chat service ONLY. Neither process
  ever writes the other's file, so there is no read-modify-write race to lose
  a push or a decision.
* PURE POLICY. `decide()` takes a plain dict and returns a plain dict: no
  clock, no file, no network, no locale. The caller gathers the facts.
* ONE MESSAGE PER TURN. The turn id is the key; a row in the out file means
  that turn is finished business forever — a service restart, a second poll
  tick or a re-drained event can never send it twice.
* PRESENCE IS EVIDENCE, NOT A GUESS. A client is present when it said so
  within `PRESENT_TTL`; a hidden tab, a closed tab, a crashed browser and a
  machine that never opened the console all read as ABSENT — which is the
  honest reading of "nobody confirmed they are looking at this".
* NO SHORTCUT AROUND THE GATE. A press carries a plan id and an action; the
  service turns it into the same Bearer `POST` the console's approval card
  makes, so a remote approval is validated by the console's own rules. The
  press itself is allowed only for a message THIS service sent to THIS chat
  (the out row has to exist) and only from an allowlisted user (the poll
  loop's existing gate).
* STALE IS NOT NEWS. An event older than `EVENT_MAX_AGE` is dropped with a
  reason instead of arriving at the phone two hours late; a plan whose store
  already closed it answers "no longer pending" rather than pretending.

English-only source (repo i18n policy); the words a person reads live in the
locale packs under `away.*`.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile state seam)

PRESENCE_FILE = "away_presence.json"
OUT_FILE = "away_out.json"

# A client's "I am here" is worth this long. The page re-states it on every
# visibility change and every 25s while visible, so three misses in a row mean
# the tab is gone — not that a single beacon was unlucky.
PRESENT_TTL = 90
MAX_CLIENTS = 8                 # remembered browser windows (bounded)
EVENT_MAX_AGE = 900             # an event older than this is stale, never news
EVENT_KEEP = 24                 # events kept in the spool (newest first)
OUT_KEEP = 48                   # out rows kept (pushed + skipped, newest first)
PUSH_CAP_HOUR = 6               # pushes per rolling hour, one phone, one hour
MAX_PLANS = 3                   # approval rows per message (buttons are big)
DONE_CHARS = 700                # how much of the answer the phone gets
TITLE_CHARS = 80                # one plan's one-line title

STATES = ("present", "away")
CLIENT_RE = re.compile(r"^[A-Za-z0-9_-]{6,40}$")
# What a phone message is allowed to be about. `s` = an agent settings plan
# (`mycore/agentplan.py`), `x` = a prepared order (`mycore/exchanges.py`).
KINDS = ("s", "x")
ACTIONS = ("a", "r")
PRESS_PREFIX = "aw:"

# A stop that ended the turn WITHOUT the owner watching it is either the
# answer (final), a truncated answer worth reading (max_iters) or a failure
# worth knowing about before the next launch (model_error). `aborted` is the
# owner's own STOP: by definition they were at the screen when it happened.
PUSH_STOPS = ("final", "max_iters", "model_error")

AWAY_DEFAULTS = {"enabled": True}
AWAY_KEYS = ("enabled",)


# ------------------------------------------------------------------ paths ---
def state_root(state_dir: str | Path | None = None) -> Path:
    """State root: the caller's explicit dir (tests), else the profile seam
    resolved at CALL time (AIDOG_MC_STATE / AIDOG_PROFILE aware)."""
    return Path(state_dir) if state_dir is not None else pp.state_dir(REPO)


def presence_path(state_dir: str | Path | None = None) -> Path:
    return state_root(state_dir) / PRESENCE_FILE


def out_path(state_dir: str | Path | None = None) -> Path:
    return state_root(state_dir) / OUT_FILE


# --------------------------------------------------------------- settings ---
def settings_block(raw: object) -> tuple[dict, str]:
    """The settings `away` block -> (clean block, parse error text).

    Absent or malformed answers the shipped defaults (the feature is on: an
    install with a phone should reach that phone without being taught to).
    An unknown key is a refusal, never silently dropped — a typo must not
    look like a working switch."""
    if raw is None:
        return dict(AWAY_DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(AWAY_DEFAULTS), "away must be an object"
    unknown = sorted(set(raw) - set(AWAY_KEYS))
    if unknown:
        return dict(AWAY_DEFAULTS), "unknown away key: " + ", ".join(unknown)
    clean = dict(AWAY_DEFAULTS)
    if "enabled" in raw:
        if not isinstance(raw["enabled"], bool):
            return dict(AWAY_DEFAULTS), "away.enabled must be true|false"
        clean["enabled"] = raw["enabled"]
    return clean, ""


# ------------------------------------------------------- presence (pure) ---
def _num(value: object) -> float | None:
    """A finite number, or None. Bools are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        val = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return val if val == val and abs(val) != float("inf") else None


def presence_prune(doc: object, now: float) -> dict:
    """Drop clients whose latest word is older than the TTL, and bound the
    map. Returns the pruned document (a new dict; the input is not mutated)."""
    clients: dict[str, dict] = {}
    raw = doc.get("clients") if isinstance(doc, dict) else None
    if not isinstance(raw, dict):
        return {"clients": {}}
    for cid, row in raw.items():
        if not isinstance(cid, str) or not CLIENT_RE.match(cid):
            continue
        if not isinstance(row, dict):
            continue
        at = _num(row.get("at"))
        state = row.get("state")
        if at is None or at > now + 5 or state not in STATES:
            continue                       # a clock from the future is not here
        if now - at > PRESENT_TTL:
            continue                       # last word is too old to count
        clients[cid] = {"state": state, "at": at}
    if len(clients) > MAX_CLIENTS:
        newest = sorted(clients.items(), key=lambda kv: kv[1]["at"],
                        reverse=True)[:MAX_CLIENTS]
        clients = dict(newest)
    return {"clients": clients}


def presence_update(doc: object, client: str, state: str, now: float) -> dict:
    """One client's word folded into the presence document (pure).

    An invalid client id or an unknown state changes nothing: the beacon is
    a claim about a WINDOW, and a window we cannot name is not evidence."""
    base = presence_prune(doc, now)
    if not isinstance(client, str) or not CLIENT_RE.match(client):
        return base
    if state not in STATES:
        return base
    base["clients"][client] = {"state": state, "at": float(now)}
    return presence_prune(base, now)


def audience(doc: object, now: float) -> str:
    """`present` when at least one fresh client says it is looking, else
    `away`. Stale, missing and malformed all read as absent — the honest
    reading of "nobody confirmed they are here"."""
    fresh = presence_prune(doc, now)["clients"]
    for row in fresh.values():
        if row.get("state") == "present":
            return "present"
    return "away"


# --------------------------------------------------------- policy (pure) ---
def decide(facts: object) -> dict:
    """One finished turn + the world around it -> {"push": bool, "kind",
    "reason"}.

    The reasons are the honest part of the feature: `off` (the switch),
    `duplicate` (this turn was already delivered), `stale` (too old to be
    news), `watched` (somebody IS looking at the console — say nothing),
    `stopped` (the owner's own STOP), `empty` (nothing was said), `cap`
    (the phone has had enough this hour). Everything else pushes once.
    """
    doc = facts if isinstance(facts, dict) else {}
    if doc.get("enabled") is False:
        return {"push": False, "kind": "", "reason": "off"}
    key = doc.get("key")
    if not isinstance(key, str) or not key.strip():
        return {"push": False, "kind": "", "reason": "invalid"}
    if doc.get("already") is True:
        return {"push": False, "kind": "", "reason": "duplicate"}
    age = _num(doc.get("age_s"))
    if age is not None and age > EVENT_MAX_AGE:
        return {"push": False, "kind": "", "reason": "stale"}
    if doc.get("audience") == "present":
        return {"push": False, "kind": "", "reason": "watched"}
    if doc.get("stop") == "aborted":
        return {"push": False, "kind": "", "reason": "stopped"}
    if doc.get("stop") not in PUSH_STOPS:
        return {"push": False, "kind": "", "reason": "unsupported"}
    plans = doc.get("plans")
    plan_rows = plans if isinstance(plans, list) else []
    plan_rows = [p for p in plan_rows if isinstance(p, dict)
                 and p.get("kind") in KINDS and isinstance(p.get("id"), str)
                 and p.get("id")]
    sent = _num(doc.get("sent_hour"))
    cap = _num(doc.get("cap"))
    cap = int(cap) if cap is not None else PUSH_CAP_HOUR
    if (sent if sent is not None else 0) >= cap:
        return {"push": False, "kind": "", "reason": "cap"}
    chars = _num(doc.get("text_chars"))
    if plan_rows:
        return {"push": True, "kind": "needs",
                "plans": plan_rows[:MAX_PLANS], "reason": "approval"}
    if chars is not None and chars <= 0:
        return {"push": False, "kind": "", "reason": "empty"}
    return {"push": True, "kind": "done", "reason": "away"}


# --------------------------------------------------------------- events ----
def make_event(*, key: str, stop: str, text: str, plans: list[dict] | None,
               audience_now: str = "away", at: float | None = None,
               surface: str = "console") -> dict:
    """One finished turn as the console records it. The text is ALREADY
    redacted by the caller (the console masks on its own outbound side) and
    bounded here, so the spool can never grow a transcript."""
    body = text if isinstance(text, str) else ""
    rows: list[dict] = []
    for plan in (plans or [])[:MAX_PLANS]:
        if not isinstance(plan, dict):
            continue
        kind = plan.get("kind")
        pid = plan.get("id")
        if kind not in KINDS or not isinstance(pid, str) or not pid:
            continue
        title = plan.get("title")
        rows.append({"kind": kind, "id": pid,
                     "title": (title if isinstance(title, str) else "")[:TITLE_CHARS]})
    return {"key": str(key), "at": float(at if at is not None else time.time()),
            "stop": str(stop), "chars": len(body),
            "text": body[:DONE_CHARS * 2],
            "audience": audience_now if audience_now in STATES else "away",
            "plans": rows, "surface": str(surface)}


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, doc) -> bool:
    """Atomic replace (tmp + rename); a failure answers False, never raises —
    a bookkeeping file must not break a turn or a poll tick."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


# ------------------------------------------------------- presence store ----
def load_presence(state_dir: str | Path | None = None) -> dict:
    doc = _load_json(presence_path(state_dir), None)
    return doc if isinstance(doc, dict) else {"clients": {}}


def save_presence(doc: dict, state_dir: str | Path | None = None) -> bool:
    return _save_json(presence_path(state_dir), doc)


def load_events(state_dir: str | Path | None = None) -> list[dict]:
    doc = _load_json(presence_path(state_dir), None)
    rows = doc.get("events") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("key"), str)]


def append_event(event: dict, *, state_dir: str | Path | None = None,
                 now: float | None = None) -> bool:
    """Console side: one event onto the spool (newest first, bounded). An
    event with the same key replaces the older row — a re-recorded turn is
    the same turn, never a second chance to be pushed."""
    if not isinstance(event, dict) or not isinstance(event.get("key"), str):
        return False
    nowt = float(now if now is not None else time.time())
    doc = load_presence(state_dir)
    rows = doc.get("events")
    rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    rows = [r for r in rows if r.get("key") != event["key"]]
    rows.insert(0, event)
    keep: list[dict] = []
    for row in rows:
        at = _num(row.get("at"))
        if at is not None and nowt - at > EVENT_MAX_AGE * 4:
            continue                       # long dead: not worth keeping
        keep.append(row)
    doc["events"] = keep[:EVENT_KEEP]
    doc.setdefault("clients", {})
    return save_presence(doc, state_dir)


# ------------------------------------------------------------- out store ----
def load_out(state_dir: str | Path | None = None) -> dict:
    doc = _load_json(out_path(state_dir), None)
    if not isinstance(doc, dict):
        return {"rows": {}}
    rows = doc.get("rows")
    doc["rows"] = rows if isinstance(rows, dict) else {}
    return doc


def save_out(doc: dict, state_dir: str | Path | None = None) -> bool:
    return _save_json(out_path(state_dir), doc)


def trim_out(doc: dict) -> dict:
    """Keep the newest OUT_KEEP rows only (both pushed and skipped)."""
    rows = doc.get("rows")
    if not isinstance(rows, dict):
        doc["rows"] = {}
        return doc
    if len(rows) > OUT_KEEP:
        ordered = sorted(rows.items(),
                         key=lambda kv: _num(kv[1].get("at")) or 0.0,
                         reverse=True)[:OUT_KEEP]
        doc["rows"] = dict(ordered)
    return doc


def already(out: object, key: str) -> bool:
    rows = out.get("rows") if isinstance(out, dict) else None
    return isinstance(rows, dict) and isinstance(key, str) and key in rows


def mark_row(key: str, row: dict, *, state_dir: str | Path | None = None) -> bool:
    """Service side: record the outcome for this turn (pushed or skipped)."""
    doc = load_out(state_dir)
    doc["rows"][str(key)] = dict(row)
    trim_out(doc)
    return save_out(doc, state_dir)


def patch_row(key: str, patch: dict, *,
              state_dir: str | Path | None = None) -> bool:
    doc = load_out(state_dir)
    row = doc["rows"].get(str(key))
    if not isinstance(row, dict):
        return False
    row.update(patch)
    return save_out(doc, state_dir)


def sent_last_hour(out: object, now: float) -> int:
    rows = out.get("rows") if isinstance(out, dict) else None
    if not isinstance(rows, dict):
        return 0
    count = 0
    for row in rows.values():
        if not isinstance(row, dict) or row.get("status") != "sent":
            continue
        at = _num(row.get("at"))
        if at is not None and 0 <= now - at <= 3600:
            count += 1
    return count


def find_row(out: object, chat, message_id, now: float | None = None) -> dict | None:
    """The out row a button press belongs to: same chat, same message.

    Only a message this service SENT can be pressed — a callback carrying a
    plan id from somewhere else has no row and is refused as stale."""
    rows = out.get("rows") if isinstance(out, dict) else None
    if not isinstance(rows, dict) or isinstance(message_id, bool):
        return None
    nowt = float(now if now is not None else time.time())
    for key, row in rows.items():
        if not isinstance(row, dict) or row.get("status") != "sent":
            continue
        if row.get("chat") != chat or row.get("message_id") != message_id:
            continue
        at = _num(row.get("at"))
        if at is not None and nowt - at > EVENT_MAX_AGE:
            continue                        # a very old message: not ours to act on
        found = dict(row)
        found["key"] = key
        return found
    return None


# ------------------------------------------------------------ press wires ---
def press_data(kind: str, plan_id: str, action: str) -> str:
    """`aw:<kind>:<plan_id>:<a|r>` — the one callback grammar this car adds
    (well inside Telegram's 64-byte callback_data limit)."""
    return f"{PRESS_PREFIX}{kind}:{plan_id}:{action}"


def parse_press(data: object) -> tuple[str, str, str] | None:
    """callback_data -> (kind, plan_id, action), or None.

    Strict: an unknown kind, an unknown action, an empty or over-long plan id
    and a trailing field all read as "not a press this module understands"."""
    if not isinstance(data, str) or not data.startswith(PRESS_PREFIX):
        return None
    parts = data[len(PRESS_PREFIX):].split(":")
    if len(parts) != 3:
        return None
    kind, plan_id, action = parts
    if kind not in KINDS or action not in ACTIONS:
        return None
    if not plan_id or len(plan_id) > 48:
        return None
    if not re.match(r"^[A-Za-z0-9_.-]+$", plan_id):
        return None
    return kind, plan_id, action


def press_path(kind: str, plan_id: str) -> str:
    """The console route a press becomes — the SAME approval endpoint the
    console's own card calls, so validation is never duplicated here."""
    if kind == "s":
        return "/api/agent/settings-plans/" + urllib.parse.quote(plan_id)
    return "/api/exchange/plans/" + urllib.parse.quote(plan_id)


def console_post(base: str, token: str, path: str, payload: dict, *,
                 opener=None, timeout: float = 10.0) -> tuple[int | None, dict, str]:
    """POST one JSON body to the loopback console with the owner's Bearer.

    Returns (status, body, error). `status` None means the console could not
    be reached (an honest "unreachable", never a fake success). The token is
    never placed in the returned text, an exception message or a log line."""
    url = str(base or "").rstrip("/") + path
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + str(token or ""),
        "User-Agent": "aidog-away",
    })
    call = opener or (lambda r, t: urllib.request.urlopen(r, timeout=t))
    try:
        with call(req, timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read(64 * 1024)
    except urllib.error.HTTPError as e:            # a refusal WITH a body
        status = getattr(e, "code", None)
        try:
            raw = e.read(64 * 1024)
        except OSError:
            raw = b""
    except (urllib.error.URLError, OSError, ValueError):
        return None, {}, "unreachable"
    try:
        doc = json.loads(raw.decode("utf-8", "replace")) if raw else {}
    except ValueError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    return (status if isinstance(status, int) else None), doc, ""


def apply_press(press: tuple[str, str, str], *, base: str, token: str,
                opener=None) -> dict:
    """One button press -> one console approval call -> a reason code the
    phone can read.

    reason: `ok` (the console accepted it), `stale` (already decided /
    expired), `unknown` (no such plan), `denied` (the console refused the
    bearer), `invalid` (the console refused the body), `unreachable` (the
    console is not answering), `error` (anything else, with its status)."""
    kind, plan_id, action = press
    status, doc, err = console_post(
        base, token, press_path(kind, plan_id),
        {"action": "approve" if action == "a" else "reject"},
        opener=opener)
    if err:
        return {"reason": err, "status": None, "detail": ""}
    detail = ""
    if isinstance(doc.get("error"), str):
        detail = doc["error"][:120]
    elif isinstance(doc.get("details"), list) and doc["details"]:
        detail = str(doc["details"][0])[:120]
    if status == 200 and doc.get("ok") is not False:
        return {"reason": "ok", "status": status, "detail": detail}
    if status == 401:
        return {"reason": "denied", "status": status, "detail": detail}
    if status == 404:
        return {"reason": "unknown", "status": status, "detail": detail}
    if status == 409:
        return {"reason": "stale", "status": status, "detail": detail}
    if status == 400:
        return {"reason": "invalid", "status": status, "detail": detail}
    return {"reason": "error", "status": status, "detail": detail}


# ------------------------------------------------------------- read face ---
def summary(state_dir: str | Path | None = None, now: float | None = None) -> dict:
    """Counts only — no chat id, no plan id, no text. The console's own
    status line and `aidog doctor` read this."""
    nowt = float(now if now is not None else time.time())
    presence = load_presence(state_dir)
    out = load_out(state_dir)
    events = load_events(state_dir)
    fresh = presence_prune(presence, nowt)["clients"]
    return {"audience": audience(presence, nowt),
            "clients": len(fresh),
            "events": len(events),
            "sent_last_hour": sent_last_hour(out, nowt),
            "rows": len(out.get("rows") or {})}
