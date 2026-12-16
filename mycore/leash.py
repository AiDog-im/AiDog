"""mycore.leash — restraint controls (car 7, D11): cross-process STOP/pause
state plus the global spend guardrails gate. (The Restraint trait.)

Two surfaces, one module:

1. CONTROL STATE — `<state>/leash.json` (profile seam `pp.state_dir`, so the
   console process and the mycore service read the SAME file):

       {"paused": bool, "reason": str, "since": float,
        "stop_seq": int, "stop_ts": float}

   * `paused` — the pause switch (owner ruling 2026-10-30: new turns are
     refused with an honest line until a HUMAN resumes; fail-closed, no
     process killed, nothing turned readonly). A MISSING file means
     "running" (fresh install); an UNREADABLE file fails CLOSED (reads as
     paused) and `resume()` rewrites the file, so one human click always
     recovers.
   * `stop_seq` — a monotonically increasing STOP counter. A turn captures
     the baseline at entry; the guards in `loop.run_turn(should_stop=...)`
     abort when the counter moves past it — a STOP only kills turns that
     were already running, never a later one.
   Reads are TTL-cached (~0.25s) because the streaming delta guard calls
   them at token frequency; writes invalidate the cache in-process.

2. GUARDRAILS GATE — settings block `guardrails = {usd_day, token_day}`
   (both 0 = off). Checked at every NEW-turn entry point (console chat, TG
   pipeline, cron prompt turn, channel webhook, v1 gateway) and around the
   service loop's automatic legs; `gate()` answers (ok, code, ctx) with
   code in {"", "paused", "budget_usd", "budget_tokens"}.

3. PER-CHAT CAP (car B-3) — settings block
   `mycore.leash.chat_caps = {enabled, tokens_day, usd_day, exempt}`
   (shipped OFF: enabled=false, both caps 0). The spend half is
   `mycore.chatbudget` (hashed per-chat attribution); `chat_gate(settings,
   chat_key)` answers (ok, code, ctx) with code "budget_chat" and ctx
   {used, limit, unit, hashed, day} — the hash, never the chat id, so a log
   line can point at the console row without printing who it is. Honest
   bound: the gate runs BEFORE a turn and the counter is written AFTER each
   model call, so a turn that starts under the cap may finish over it by
   that one turn's own spend; the NEXT turn is refused. A zero-token leg
   spends nothing and is never blocked.
   Data source: `mycore.meter` (today = UTC day) + `usage.model_pricing`
   (CNY per 1M). USD conversion resolves, in order: `settings.fx_rate` when
   the display currency is USD (manual, offline-safe) -> a shared
   `<state>/fx_usd.json` cache (6h positive / 5min negative TTL, at most one
   network fetch per window) -> honest `unknown` (does NOT block and never
   renders as OK — the token guard still applies). `usd_day = 0` never
   touches the network.

Honesty notes:
  * meter inactive (nothing measured today) -> budget states are "unknown",
    never "ok" and never blocking — an instrumentation gap must not read as
    a pass, and must not brick the product either.
  * a turn aborted mid-stream leaves that partial call un-metered (the
    provider billed it, our row is dropped with the abort) — an accepted,
    documented undercount on manual STOP only.
  * budget day = UTC day (meter file names), reset 00:00 UTC.

Owner rulings (binding): STOP = stop the current turn + a resumable
"pause automatic actions" switch (fail-closed resume); budget = USD-primary
+ a loose token guard, over-limit refuses NEW turns with an honest message.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (profile path seam)

# ----------------------------------------------------------------- state ---

STATE_FILE_NAME = "leash.json"
FX_FILE_NAME = "fx_usd.json"

READ_TTL = 0.25            # seconds — delta-guard cache window
FX_TTL = 6 * 3600          # positive FX cache (mirrors display_fx)
FX_NEG_TTL = 300           # negative FX cache (a dead endpoint stays cheap)
FX_TIMEOUT = 4             # seconds; one fetch per window, never per turn

_cache_lock = threading.Lock()
_cache: dict = {"ts": 0.0, "doc": None}
_fx_lock = threading.Lock()


def state_path() -> Path:
    return pp.state_dir(REPO) / STATE_FILE_NAME


def _default() -> dict:
    return {"paused": False, "reason": "", "since": 0.0,
            "stop_seq": 0, "stop_ts": 0.0}


def _normalize(doc: object) -> dict:
    """Any dict -> the full shape with coerced types (partial writes tolerated)."""
    out = _default()
    if isinstance(doc, dict):
        out["paused"] = bool(doc.get("paused", False))
        reason = doc.get("reason")
        out["reason"] = str(reason)[:200] if reason else ""
        try:
            out["since"] = float(doc.get("since") or 0.0)
        except (TypeError, ValueError):
            pass
        seq = doc.get("stop_seq")
        out["stop_seq"] = seq if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0 else 0
        try:
            out["stop_ts"] = float(doc.get("stop_ts") or 0.0)
        except (TypeError, ValueError):
            pass
    return out


def _read_uncached() -> dict:
    """Missing file = running (fresh install). Unreadable/corrupt = PAUSED
    (fail-closed) with an honest reason — `resume()` rewrites the file, so a
    human always recovers with one click."""
    path = state_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _default()
    except OSError:
        doc = _default()
        doc.update(paused=True, reason="control state unreadable (fail-closed)")
        return doc
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        doc = _default()
        doc.update(paused=True, reason="control state corrupt (fail-closed)")
        return doc
    return _normalize(parsed)


def read_state(ttl: float = READ_TTL) -> dict:
    """Fresh-enough control state (TTL cache for the streaming guard)."""
    now = time.monotonic()
    with _cache_lock:
        if _cache["doc"] is not None and now - _cache["ts"] < ttl:
            return dict(_cache["doc"])
    doc = _read_uncached()
    with _cache_lock:
        _cache["ts"] = now
        _cache["doc"] = doc
    return dict(doc)


def _write(doc: dict) -> dict:
    """Atomic persist (tmp + os.replace) + in-process cache refresh.
    A write failure propagates as OSError — the caller answers honestly."""
    doc = _normalize(doc)
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    with _cache_lock:
        _cache["ts"] = time.monotonic()
        _cache["doc"] = doc
    return dict(doc)


def set_paused(paused: bool, reason: str = "") -> dict:
    doc = read_state()
    doc["paused"] = bool(paused)
    doc["reason"] = (str(reason)[:200] if paused and reason else "")
    doc["since"] = time.time()
    return _write(doc)


def pause(reason: str = "manual") -> dict:
    return set_paused(True, reason)


def resume() -> dict:
    """Human action only (fail-closed): this is the one click that clears a
    pause AND rewrites a corrupt state file back to a valid one."""
    return set_paused(False, "")


def stop_baseline() -> int:
    """Capture BEFORE a turn starts: only a later request_stop() aborts it.
    Always a FRESH file read (ttl=0): this one-shot capture may never be
    served from the streaming guard's 0.25s cache — a stale entry could
    under-count the counter and abort a turn nobody stopped."""
    return int(read_state(ttl=0).get("stop_seq") or 0)


def request_stop() -> dict:
    """STOP = move the counter. Returns the fresh state."""
    doc = read_state()
    doc["stop_seq"] = int(doc.get("stop_seq") or 0) + 1
    doc["stop_ts"] = time.time()
    return _write(doc)


def stop_requested(baseline: int, ttl: float = READ_TTL) -> bool:
    """True when a STOP landed after `baseline` was captured."""
    try:
        return int(read_state(ttl=ttl).get("stop_seq") or 0) > int(baseline)
    except (TypeError, ValueError):
        return False


# ------------------------------------------------------------ guardrails ---

DEFAULT_GUARDRAILS = {"usd_day": 0.0, "token_day": 0}
USDay_MAX = 100000.0
TOKEN_DAY_MAX = 10_000_000_000


def validate_guardrails(doc: object) -> tuple[dict, list[str]]:
    """Grammar for the settings `guardrails` block (single source of truth
    for the console write path and load_settings). 0 = off (opt-in guard);
    bool is refused (it is not a number); values are bounded; the offending
    VALUE is never echoed."""
    if not isinstance(doc, dict):
        return {}, ["guardrails must be an object"]
    errors: list[str] = []
    clean: dict = {}
    for key in doc:
        if key not in DEFAULT_GUARDRAILS:
            errors.append(f"unknown guardrails key: {key}")
    if "usd_day" in doc:
        val = doc["usd_day"]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            errors.append("guardrails.usd_day must be a number (0 = off)")
        elif not 0 <= float(val) <= USDay_MAX:
            errors.append(f"guardrails.usd_day must be in 0..{USDay_MAX:g} (0 = off)")
        else:
            clean["usd_day"] = float(val)
    if "token_day" in doc:
        val = doc["token_day"]
        if isinstance(val, bool) or not isinstance(val, int):
            errors.append("guardrails.token_day must be an integer (0 = off)")
        elif not 0 <= val <= TOKEN_DAY_MAX:
            errors.append(f"guardrails.token_day must be in 0..{TOKEN_DAY_MAX} (0 = off)")
        else:
            clean["token_day"] = int(val)
    return clean, errors


def _guardrails(settings: dict | None) -> dict:
    """Validated view of the block; anything unusable collapses to 0 = off
    (a broken guard must never brick turns — it just stops guarding, and
    GET /api/control shows the zeros)."""
    raw = (settings or {}).get("guardrails")
    clean, _ = validate_guardrails(raw if raw is not None else DEFAULT_GUARDRAILS)
    out = dict(DEFAULT_GUARDRAILS)
    out.update(clean)
    return out


# ---------------------------------------------------------- chat caps -----
# Car B-3: per-chat spend caps. The attribution half lives in
# `mycore.chatbudget` (hashed keys, UTC days, 64-row LRU); this half owns the
# grammar and the gate. Shipped OFF: `enabled: false`, both caps 0 — a fresh
# install behaves exactly as today (the same "constraint on, feature off"
# posture the proactive budget uses).

DEFAULT_CHAT_CAPS = {"enabled": False, "tokens_day": 0, "usd_day": 0.0,
                     "exempt": []}
CHAT_EXEMPT_MAX = 8
# The closed set of chat keys (design section 1): the two shared buckets plus
# a literal Telegram chat / scheduled job the owner names. No free text — an
# exempt entry is either a documented bucket or an id shape.
CHAT_KEY_RE = re.compile(r"^(?:console|bg|tg:[^\s\x00-\x1f]{1,64}"
                         r"|cron:[^\s\x00-\x1f]{1,64})$")


class LeashConfigError(Exception):
    """Grammar violation; the message names the field, never a value."""


def _parse_chat_caps(block: object) -> dict:
    clean = {**DEFAULT_CHAT_CAPS, "exempt": []}
    if block is None:
        return clean
    if not isinstance(block, dict):
        raise LeashConfigError("mycore.leash.chat_caps must be an object")
    for key, val in block.items():
        if key not in DEFAULT_CHAT_CAPS:
            raise LeashConfigError(
                f"unknown mycore.leash.chat_caps key: {str(key)[:40]}")
        if key == "enabled":
            if not isinstance(val, bool):
                raise LeashConfigError(
                    "mycore.leash.chat_caps.enabled must be a boolean")
            clean["enabled"] = val
        elif key == "tokens_day":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not 0 <= val <= TOKEN_DAY_MAX:
                raise LeashConfigError(
                    "mycore.leash.chat_caps.tokens_day must be an integer "
                    f"of 0..{TOKEN_DAY_MAX} (0 = off)")
            clean["tokens_day"] = int(val)
        elif key == "usd_day":
            if isinstance(val, bool) or not isinstance(val, (int, float)) \
                    or not 0 <= float(val) <= USDay_MAX:
                raise LeashConfigError(
                    "mycore.leash.chat_caps.usd_day must be a number of "
                    f"0..{USDay_MAX:g} (0 = off)")
            clean["usd_day"] = float(val)
        else:                                  # exempt
            if not isinstance(val, list) or len(val) > CHAT_EXEMPT_MAX:
                raise LeashConfigError(
                    "mycore.leash.chat_caps.exempt must be a list of at "
                    f"most {CHAT_EXEMPT_MAX} keys (console | bg | tg:<id> "
                    "| cron:<id>)")
            entries: list[str] = []
            for item in val:
                if not isinstance(item, str) or not CHAT_KEY_RE.match(item):
                    raise LeashConfigError(
                        "mycore.leash.chat_caps.exempt entries must be "
                        "console | bg | tg:<id> | cron:<id>")
                if item not in entries:
                    entries.append(item)
            clean["exempt"] = entries
    return clean


def parse_config(block: object) -> dict:
    """Validate one `mycore.leash` block; raise on the FIRST error.

    Absent/None -> the documented defaults (shipped OFF). Unknown fields are
    refused so a typo can never look like a switch that does nothing."""
    clean = {"chat_caps": _parse_chat_caps(None)}
    if block is None:
        return clean
    if not isinstance(block, dict):
        raise LeashConfigError("mycore.leash must be an object")
    for key, val in block.items():
        if key != "chat_caps":
            raise LeashConfigError(f"unknown mycore.leash key: {str(key)[:40]}")
        clean["chat_caps"] = _parse_chat_caps(val)
    return clean


def _chat_caps(settings: dict | None) -> dict:
    """Validated view of the block; anything unusable collapses to OFF (a
    broken cap must never brick turns — it just stops capping, and
    GET /api/control shows the shipped zeros)."""
    raw = (settings or {}).get("mycore")
    block = raw.get("leash") if isinstance(raw, dict) else None
    try:
        return parse_config(block)["chat_caps"]
    except LeashConfigError:
        return {**DEFAULT_CHAT_CAPS, "exempt": []}


def _chat_usd(settings: dict | None, row: dict) -> float | None:
    """USD cost of ONE chat row, priced through the EXISTING
    `usage.model_pricing` table (no second pricing table) and the shared FX
    cache. Per-chat rows carry the in/out split, not a model, so the price
    is the table's `default` row — an install that prices per model gets
    `default`; no default row -> honest None (the guard does not block)."""
    usage = (settings or {}).get("usage")
    table = usage.get("model_pricing") if isinstance(usage, dict) else None
    price = table.get("default") if isinstance(table, dict) else None
    if not isinstance(price, dict):
        return None
    try:
        pin = float(price.get("in"))
        pout = float(price.get("out"))
    except (TypeError, ValueError):
        return None
    if pin < 0 or pout < 0:
        return None
    cny = (int(row.get("in") or 0) / 1e6 * pin
           + int(row.get("out") or 0) / 1e6 * pout)
    rate, _source = usd_rate(settings)
    if not rate:
        return None
    return round(cny / rate, 6)


def chat_gate(settings: dict | None, chat_key: str,
              now: float | None = None) -> tuple[bool, str, dict]:
    """The per-chat cap: (ok, code, ctx). code "" = allowed, else
    "budget_chat" with ctx {used, limit, unit, hashed, day}.

    * `enabled: false` (the shipped default) touches no file at all.
    * an exempt key is never counted against.
    * an unknown count (no file, corrupt store) NEVER blocks — the repo
      doctrine — and the console row renders it as unknown, not OK.
    * both caps 0 = off; either one over refuses the NEXT turn."""
    from . import chatbudget

    caps = _chat_caps(settings)
    key = str(chat_key or "")
    if not caps["enabled"] or not key or key in caps["exempt"]:
        return True, "", {}
    row = chatbudget.used(key, now=now)
    if not row.get("available"):
        return True, "", {}
    ctx_base = {"hashed": row.get("hashed") or "", "day": "utc"}
    tokens = int(row.get("tokens") or 0)
    if caps["tokens_day"] > 0 and tokens > caps["tokens_day"]:
        return False, "budget_chat", {**ctx_base, "used": tokens,
                                      "limit": caps["tokens_day"],
                                      "unit": "tokens"}
    if caps["usd_day"] > 0:
        cost = _chat_usd(settings, row)
        if cost is not None and cost > caps["usd_day"]:
            return False, "budget_chat", {**ctx_base, "used": cost,
                                          "limit": caps["usd_day"],
                                          "unit": "usd"}
    return True, "", {}


def chat_status(settings: dict | None, labels: dict | None = None,
                now: float | None = None) -> dict:
    """The CONTROL card's read model: the caps plus today's per-chat rows.

    Row labels come from `labels` (hash -> the name the console already
    shows: `tg 3430`, `console`, `cron <id>`, `bg`). An unmapped hash is
    rendered as `chat <first 8 hex>` — never a fabricated id. Nothing here
    is sent anywhere."""
    from . import chatbudget

    caps = _chat_caps(settings)
    table = chatbudget.rows(now=now)
    labels = labels or {}
    rows: list[dict] = []
    worst = "off"
    for row in table.get("rows") or []:
        hashed = str(row.get("hashed") or "")
        usd = _chat_usd(settings, row) if caps["usd_day"] > 0 else None
        over = ((caps["tokens_day"] > 0
                 and int(row.get("tokens") or 0) > caps["tokens_day"])
                or (usd is not None and caps["usd_day"] > 0
                    and usd > caps["usd_day"]))
        rows.append({"hashed": hashed,
                     "label": str(labels.get(hashed) or f"chat {hashed[:8]}"),
                     "tokens": int(row.get("tokens") or 0),
                     "calls": int(row.get("calls") or 0),
                     "usd": usd,
                     "over": over})
        if over:
            worst = "over"
    enabled = bool(caps["enabled"])
    state = "off" if not enabled else (
        worst if worst == "over" else
        ("ok" if table.get("available") else "unknown"))
    return {"enabled": enabled, "tokens_day": caps["tokens_day"],
            "usd_day": caps["usd_day"], "exempt": list(caps["exempt"]),
            "available": bool(table.get("available")),
            "reason": str(table.get("reason") or ""),
            "state": state, "day": "utc", "rows": rows}


# --------------------------------------------------------------- fx (USD) --

def _fx_path() -> Path:
    return pp.state_dir(REPO) / FX_FILE_NAME


def _fx_cached() -> tuple[float | None, str]:
    try:
        doc = json.loads(_fx_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "none"
    age = time.time() - float(doc.get("ts") or 0)
    if doc.get("error"):
        return None, "cooling" if age < FX_NEG_TTL else "none"
    rate = doc.get("rate")
    if isinstance(rate, (int, float)) and not isinstance(rate, bool) \
            and rate > 0 and age < FX_TTL:
        return float(rate), "cache"
    return None, "none"


def _fx_store(payload: dict) -> None:
    try:
        path = _fx_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass                     # cache is an optimization, never fatal


def usd_rate(settings: dict | None) -> tuple[float | None, str]:
    """CNY per 1 USD for budget conversion. Sources (offline-first):
    manual `settings.fx_rate` when the display currency is USD -> shared
    6h cache (one fetch per window across both processes) -> None."""
    settings = settings or {}
    manual = settings.get("fx_rate")
    cur = settings.get("currency")
    if cur == "USD" and isinstance(manual, (int, float)) \
            and not isinstance(manual, bool) and float(manual) > 0:
        return float(manual), "manual"
    rate, src = _fx_cached()
    if rate is not None:
        return rate, src
    if src == "cooling":
        return None, "cooling"
    with _fx_lock:
        rate, src = _fx_cached()          # another thread may have filled it
        if rate is not None or src == "cooling":
            return rate, src
        try:
            with urllib.request.urlopen(
                    "https://open.er-api.com/v6/latest/USD",
                    timeout=FX_TIMEOUT) as resp:
                doc = json.loads(resp.read().decode("utf-8", "replace"))
            val = float((doc.get("rates") or {}).get("CNY") or 0)
            if doc.get("result") == "success" and val > 0:
                _fx_store({"rate": round(val, 6), "ts": time.time()})
                return round(val, 6), "auto"
        except Exception:  # noqa: BLE001 — honest degradation, never fatal
            pass
        _fx_store({"error": True, "ts": time.time()})
    return None, "unavailable"


# --------------------------------------------------------------- budget ----

# Car OPS-2: the owner's own early-warning number. A budget that is 70% spent
# is announced while there is still room to act; it is not a second limit
# (nothing is refused at 70%) and it is not a guess (an unmeasurable spend has
# no percentage at all).
NEAR_RATIO = 0.7


def _spent_state(used, cap) -> tuple[str, int | None]:
    """(state, whole percent) for one half of the budget.

    `over` keeps its meaning for the gate; `near` is the new early warning; a
    spend that cannot be measured stays `unknown` and carries NO percent
    (`None` is not `0`) — a ring must never draw a fraction nobody measured.
    """
    if not isinstance(cap, int) or isinstance(cap, bool) or cap <= 0:
        return "off", None
    if used is None or isinstance(used, bool) or not isinstance(used, (int, float)):
        return "unknown", None
    try:
        ratio = float(used) / float(cap)
    except (TypeError, ValueError, ZeroDivisionError):
        return "unknown", None
    pct = max(0, min(100, int(ratio * 100)))
    if ratio > 1.0:
        return "over", pct
    if ratio >= NEAR_RATIO:
        return "near", pct
    return "ok", pct


def budget_status(settings: dict | None, now: float | None = None) -> dict:
    """Today's (UTC) spend vs the guardrails -> the read model the console
    card and GET /api/control render. States: off | ok | near | over | unknown.

    `near` (car OPS-2) is the 70% warning: still allowed, but worth saying out
    loud before the limit refuses a turn. Each half also carries `pct` — the
    whole number the ring prints, or `null` when there is nothing to measure.
    """
    from . import meter                          # local: inert unless activated

    guard = _guardrails(settings)
    settings = settings or {}
    out: dict = {
        "limits": {"usd_day": guard["usd_day"],
                   "token_day": guard["token_day"]},
        "usd": {"limit": guard["usd_day"], "used": None, "state": "off",
                "pct": None, "rate": None, "rate_source": None},
        "tokens": {"limit": guard["token_day"], "used": None, "state": "off",
                   "pct": None},
        "day": "utc",
    }
    if guard["usd_day"] <= 0 and guard["token_day"] <= 0:
        return out                       # both off: no meter read, no network

    usage = meter.read(days=1)
    if not usage.get("available"):
        out["usd"]["state"] = "unknown"
        out["tokens"]["state"] = "unknown"
        out["reason"] = str(usage.get("reason") or "meter inactive")
        return out

    tokens = int(usage.get("in_tokens") or 0) + int(usage.get("out_tokens") or 0)
    out["tokens"]["used"] = tokens
    out["tokens"]["state"], out["tokens"]["pct"] = _spent_state(
        tokens, guard["token_day"])

    if guard["usd_day"] > 0:
        pricing = settings.get("usage", {}).get("model_pricing") \
            if isinstance(settings.get("usage"), dict) else None
        pricing = pricing if isinstance(pricing, dict) else {}
        cost = meter.estimate_cost(usage, pricing)
        cny = cost.get("total_cny")
        if cny is None:
            out["usd"]["state"] = "unknown"
            out["reason"] = "no price configured for today's models"
        else:
            rate, source = usd_rate(settings)
            out["usd"]["rate"] = rate
            out["usd"]["rate_source"] = source
            if rate is None:
                out["usd"]["state"] = "unknown"
                out["reason"] = f"usd rate unavailable ({source})"
            else:
                used = round(float(cny) / rate, 6)
                out["usd"]["used"] = used
                out["usd"]["state"], out["usd"]["pct"] = _spent_state(
                    used, guard["usd_day"])
    return out


def gate(settings: dict | None = None, *, turns: bool = True,
         ttl: float = READ_TTL) -> tuple[bool, str, dict]:
    """The new-turn gate: (ok, code, ctx). code "" = allowed, else one of
    "paused" | "budget_usd" | "budget_tokens"; ctx carries the honest numbers
    for both the console detail line and the localized service reply.
    `turns=False` checks the PAUSE switch only — for the pure automatic legs
    (sniff sweep, evolution reflect) that spend no model tokens, so a budget
    hold never silences the senses while paused-state remains the owner's
    explicit kill switch."""
    state = read_state(ttl=ttl)
    if state.get("paused"):
        return False, "paused", {"reason": state.get("reason") or "",
                                 "since": state.get("since") or 0.0}
    if not turns:
        return True, "", {}
    status = budget_status(settings)
    limits = status["limits"]
    if limits["usd_day"] > 0:
        usd = status["usd"]
        if usd["state"] == "over":
            return False, "budget_usd", {
                "used": usd.get("used"), "limit": usd.get("limit"),
                "day": "utc"}
        if usd["state"] == "unknown":
            # unknown never blocks (documented) and never renders as OK —
            # the token guard below still applies.
            pass
    if limits["token_day"] > 0:
        tok = status["tokens"]
        if tok["state"] == "over":
            return False, "budget_tokens", {
                "used": tok.get("used"), "limit": tok.get("limit"),
                "day": "utc"}
    return True, "", {}


def block_detail(code: str, ctx: dict) -> str:
    """English detail line for HTTP responses (server-side messages stay
    English per the i18n policy; the TG leg localizes the same code)."""
    if code == "paused":
        reason = str(ctx.get("reason") or "").strip()
        base = "paused — resume from the console to accept new turns"
        return f"{base} ({reason})" if reason else base
    if code == "budget_usd":
        return (f"daily budget reached: "
                f"${float(ctx.get('used') or 0):.2f} / "
                f"${float(ctx.get('limit') or 0):.2f} — new turns are "
                f"refused until 00:00 UTC")
    if code == "budget_tokens":
        return (f"token guard reached: {int(ctx.get('used') or 0):,} / "
                f"{int(ctx.get('limit') or 0):,} today (UTC) — new turns "
                f"are refused until 00:00 UTC")
    if code == "budget_chat":
        if str(ctx.get("unit") or "tokens") == "usd":
            return (f"this conversation has used its daily budget "
                    f"(${float(ctx.get('used') or 0):.2f} / "
                    f"${float(ctx.get('limit') or 0):.2f}) — raise the cap "
                    f"under Settings > Control, or wait for tomorrow (UTC)")
        return (f"this conversation has used its daily budget "
                f"({int(ctx.get('used') or 0):,} / "
                f"{int(ctx.get('limit') or 0):,} tokens) — raise the cap "
                f"under Settings > Control, or wait for tomorrow (UTC)")
    return code
