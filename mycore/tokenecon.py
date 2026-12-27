"""mycore.tokenecon — car A-5: answer state questions without a model call.

Design authority: docs/design/token_economy_design.md.

The measured problem this module exists for (car A-2 stress ledger): the
question "check my OKX balance" cost **22 tool calls, 114k input tokens and
92 seconds** before the answer was "there is no such tool and no credential".
Both facts were already available for free — the registry knows which tools
exist, `mycore.exchanges.catalog()` knows which venue lacks which slot — so
the spent tokens bought nothing but exploration.

Three surfaces, one module:

  try_answer()  the ZERO-token lane. A CLOSED set of four state kinds
                (`tools`, `slots`, `runtime`, `usage`) is answered from local
                directories: no model call, no network, no write. Anything
                else — and anything that also asks for work — returns None so
                the caller falls through to the model exactly as before.
  digest()      the SMALL-token lane: one bounded block for the system stack
                carrying the facts the model would otherwise probe for
                (exchange readiness, runtime identity, today's usage) and the
                rule "never probe a capability". It lists the tool roster only
                when the schemas hide it (lazy mode).
  arm_lazy()    the two-stage schema switch: advertise the core tool set,
                expand on demand through `tool_search`, and let a direct call
                to a known-but-unadvertised tool dispatch anyway.

Honesty rules this module keeps (design §3):

  * every answer is a fact from a directory that already exists on disk;
  * a credential answer carries slot NAMES and presence only — a value never
    leaves `mycore.envslots`, exactly like every other read path;
  * "I spent nothing" is said out loud: the reply footer names it and the
    caller logs one ZERO_TOKEN line, so an audit can point at the turn;
  * a fact source that is unavailable is reported as unavailable — never
    guessed, and never a reason to spend tokens instead.

English-only source (repo i18n policy); user-visible text comes from the
locale packs through the caller's `t()` callable.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from . import exchanges

REPO = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- settings ---
DEFAULT_SETTINGS = {
    "zero_token": True,       # the deterministic lane; off = pre-car behavior
    "digest": True,           # the capability snapshot in the system stack
    "lazy_tools": True,       # two-stage schemas above the threshold
    "lazy_min_tools": 8,      # at or below this, everything stays advertised
    "max_chars": 140,         # longer messages are never state pings
}
MAX_CHARS_MIN, MAX_CHARS_MAX = 40, 400
LAZY_MIN_TOOLS_MIN, LAZY_MIN_TOOLS_MAX = 1, 200

# The tools a lazy turn always advertises in full: the file/shell/search
# primitives plus the discovery tool itself. Measured at the time of writing:
# 11 tools / ~4.4k chars instead of 25 tools / ~15.9k chars.
LAZY_CORE = ("read_file", "write_file", "edit_file", "send_file", "run_bash",
             "grep", "glob", "http_fetch", "skill_route", "settings",
             "tool_search")
TOOL_SEARCH_MAX = 4              # names per tool_search call
TOOL_SEARCH_CHARS = 4000         # hard bound on one tool_search result
DIGEST_ROSTER_CAP = 40           # roster rows in the digest (lazy mode only)
KINDS = ("tools", "slots", "runtime", "usage")


class TokenEconError(Exception):
    """Grammar violation; the message names the field, never a value."""


def parse_config(block: object) -> dict:
    """Validate one `mycore.tokenecon` block; raise on the FIRST error.

    Absent/None -> the documented defaults (this car's behaviour, which is
    also the honest shipped state). Unknown fields are refused so a typo can
    never look like a switch that does nothing."""
    clean = dict(DEFAULT_SETTINGS)
    if block is None:
        return clean
    if not isinstance(block, dict):
        raise TokenEconError("mycore.tokenecon must be an object")
    for key, val in block.items():
        if key not in DEFAULT_SETTINGS:
            raise TokenEconError(f"unknown mycore.tokenecon key: {str(key)[:40]}")
        if key in ("zero_token", "digest", "lazy_tools"):
            if not isinstance(val, bool):
                raise TokenEconError(f"mycore.tokenecon.{key} must be a boolean")
            clean[key] = val
        elif key == "lazy_min_tools":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not LAZY_MIN_TOOLS_MIN <= val <= LAZY_MIN_TOOLS_MAX:
                raise TokenEconError(
                    "mycore.tokenecon.lazy_min_tools must be an integer of "
                    f"{LAZY_MIN_TOOLS_MIN}..{LAZY_MIN_TOOLS_MAX}")
            clean[key] = val
        elif key == "max_chars":
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not MAX_CHARS_MIN <= val <= MAX_CHARS_MAX:
                raise TokenEconError(
                    "mycore.tokenecon.max_chars must be an integer of "
                    f"{MAX_CHARS_MIN}..{MAX_CHARS_MAX}")
            clean[key] = val
    return clean


def safe_config(block: object) -> tuple[dict, str]:
    """parse_config, fail-soft: (defaults, reason) instead of raising. The
    reason is a field name — never the rejected value."""
    try:
        return parse_config(block), ""
    except TokenEconError as e:
        text = str(e)
        m = re.search(r"mycore\.tokenecon\.([A-Za-z_]+)", text)
        return dict(DEFAULT_SETTINGS), (m.group(1) if m else text[:40])[:40]


def settings_block(settings: object) -> dict:
    """The live block out of a settings document (``mycore.tokenecon``)."""
    mc = settings.get("mycore") if isinstance(settings, dict) else None
    block = mc.get("tokenecon") if isinstance(mc, dict) else None
    return block if isinstance(block, dict) else {}


def config(settings: object = None) -> dict:
    """Effective config for a caller that holds a settings document."""
    if settings is None:
        return dict(DEFAULT_SETTINGS)
    return safe_config(settings_block(settings))[0]


def version_string() -> str:
    """Product version, read at call time (never cached) — the same source
    `cli.resolve_runtime_facts` uses; a release bump is live immediately."""
    try:
        return (REPO / "VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


# --------------------------------------------------------------- counters ---
# Process-local, counts only (no text, no ids): what the lane answered and how
# many model calls it saved. Read by GET /api/capabilities; reset by tests.
_stats_lock = threading.Lock()
_stats: dict = {"answers": 0, "by_kind": {}, "saved_calls": 0}


def stats() -> dict:
    with _stats_lock:
        return {"answers": _stats["answers"],
                "by_kind": dict(_stats["by_kind"]),
                "saved_calls": _stats["saved_calls"]}


def reset_stats() -> None:
    with _stats_lock:
        _stats.update({"answers": 0, "by_kind": {}, "saved_calls": 0})


def _note(kind: str) -> None:
    with _stats_lock:
        _stats["answers"] += 1
        _stats["by_kind"][kind] = _stats["by_kind"].get(kind, 0) + 1
        # One saved call per answered state question is the honest floor: the
        # pre-car path always spent at least one model call on it.
        _stats["saved_calls"] += 1


# ------------------------------------------------------------- classifier ---
# A CLOSED question set. The patterns are deliberately literal: a false
# positive costs an answer the model should have given, so the lane only fires
# on textbook phrasing, and a veto word (any request to DO something) cancels
# it outright.
_TOOLS_EN = (r"\bwhat tools\b", r"\bwhich tools\b", r"\blist (your |the )?tools\b",
             r"\btool (list|roster|inventory|catalog)\b",
             r"\bwhat tools (do|can) you\b", r"\bdo you have (a |any )?tool\b")
_TOOLS_ZH = (r"\u54ea\u4e9b\u5de5\u5177", r"\u4ec0\u4e48\u5de5\u5177", r"\u6709\u4ec0\u4e48\u5de5\u5177", r"\u5de5\u5177\u5217\u8868", r"\u5de5\u5177\u6e05\u5355",
             r"\u6709\u6ca1\u6709\u5de5\u5177")
_RUNTIME_EN = (r"\bwhat version\b", r"\bwhich version\b", r"\byour version\b",
               r"\bwhat model\b", r"\bwhich model\b",
               r"\bare you (running|online|up)\b", r"\byour status\b")
_RUNTIME_ZH = (r"\u7248\u672c", r"\u4ec0\u4e48\u6a21\u578b", r"\u54ea\u4e2a\u6a21\u578b", r"\u5728\u8fd0\u884c", r"\u5728\u7ebf\u5417", r"\u72b6\u6001")
_USAGE_EN = (r"\bhow much (have you |did you )?(spent|used|cost)\b",
             r"\btoken usage\b", r"\busage today\b",
             r"\btoday'?s (usage|cost|spend|tokens)\b")
_USAGE_ZH = (r"\u82b1\u4e86\u591a\u5c11", r"\u7528\u4e86\u591a\u5c11", r"\u7528\u91cf", r"\u82b1\u8d39", r"\u6d88\u8017\u4e86\u591a\u5c11")
# "which exchanges/venues do you support" — a catalog question, no live read.
_CATALOG_EN = (r"\bwhich exchanges\b", r"\bwhat exchanges\b",
               r"\bwhich venues\b", r"\bexchanges (do|can) you\b",
               r"\bwhich (cex|brokers)\b")
_CATALOG_ZH = (r"\u54ea\u4e9b\u4ea4\u6613\u6240", r"\u4ec0\u4e48\u4ea4\u6613\u6240", r"\u652f\u6301\u54ea\u4e9b", r"\u4ea4\u6613\u6240\u5217\u8868")
# A LIVE read (needs the venue's own API) or a "is it wired up" question.
_LIVE_EN = (r"\bbalance", r"\bportfolio", r"\bholdings?\b", r"\bpositions?\b",
            r"\borders?\b", r"\baccount\b", r"\bfunds?\b",
            r"\bconnected\b", r"\bconfigured\b", r"\bcredentials?\b",
            r"\bapi ?keys?\b", r"\bsecrets?\b")
_LIVE_ZH = (r"\u4f59\u989d", r"\u6301\u4ed3", r"\u4ed3\u4f4d", r"\u8ba2\u5355", r"\u8d44\u4ea7", r"\u8d26\u6237",
            r"\u63a5\u5165", r"\u914d\u7f6e", r"\u51ed\u636e", r"\u5bc6\u94a5", r"\u6709\u6ca1\u6709", r"\u914d\u597d", r"\u8fde\u4e0a",
            r"\u586b\u597d")
# A request to DO something: never a state ping, always the model's job.
_VETO = (r"\b(set|add|create|delete|remove|buy|sell|place|cancel|send|install|"
         r"upgrade|restart|start|stop|write|save|download|upload|transfer)\b",
         r"\u8bbe\u7f6e", r"\u4fee\u6539", r"\u6dfb\u52a0", r"\u5220\u9664", r"\u4e70", r"\u5356", r"\u4e0b\u5355", r"\u53d1\u9001",
         r"\u5b89\u88c5", r"\u5347\u7ea7", r"\u91cd\u542f", r"\u5f00\u542f", r"\u5173\u95ed", r"\u5199\u5165", r"\u4fdd\u5b58", r"\u8f6c\u8d26")

_MAX_WORDS = 22                  # an English sentence this short is a ping


def _hit(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(p, text) for p in patterns)


def _venues_in(text: str) -> list[str]:
    """CEX venues named in the message (key or label, lowercase)."""
    found = []
    for key in exchanges.CEX_VENUES:
        v = exchanges.VENUES[key]
        if key in text or v.label.lower() in text:
            found.append(key)
    return found


def classify(text: object, *, block: object = None) -> dict | None:
    """The closed-set router. None = not a state question (fall through).

    Returns {"kind": <one of KINDS>, "venues": [keys], "live": bool} for a
    question this module is allowed to answer, or None. Never raises."""
    cfg = safe_config(block)[0]
    if not cfg["zero_token"]:
        return None
    if not isinstance(text, str):
        return None
    raw = " ".join(text.split())
    if not raw or len(raw) > int(cfg["max_chars"]):
        return None
    if raw.startswith("/"):                      # a command, never a question
        return None
    low = raw.lower()
    if _hit(low, _VETO):
        return None
    if _hit(low, _TOOLS_EN + _TOOLS_ZH):
        return {"kind": "tools", "venues": [], "live": False}
    if _hit(low, _USAGE_EN + _USAGE_ZH):
        return {"kind": "usage", "venues": [], "live": False}
    if _hit(low, _RUNTIME_EN + _RUNTIME_ZH):
        return {"kind": "runtime", "venues": [], "live": False}
    venues = _venues_in(low)
    if venues and _hit(low, _LIVE_EN + _LIVE_ZH):
        # "is it wired up" (no live read implied) vs "read my balance".
        config_only = not _hit(low, (r"\bbalance", r"\bportfolio", r"\bholdings?\b",
                                     r"\bpositions?\b", r"\borders?\b",
                                     r"\u4f59\u989d", r"\u6301\u4ed3", r"\u4ed3\u4f4d", r"\u8ba2\u5355"))
        return {"kind": "slots", "venues": venues, "live": not config_only}
    if _hit(low, _CATALOG_EN + _CATALOG_ZH):
        return {"kind": "slots", "venues": [], "live": False}
    return None


# ------------------------------------------------------------------ facts ---
def _first_sentence(text: str, cap: int = 96) -> str:
    """First sentence of a tool description (the zero-token roster's line)."""
    line = " ".join(str(text or "").split())
    for mark in (". ", "; ", " — "):
        idx = line.find(mark)
        if 0 < idx <= cap:
            line = line[:idx]
            break
    return line[:cap]


def tool_rows(registry) -> list[dict]:
    """[{name, description}] straight off the registry (short one-liners)."""
    rows: list[dict] = []
    tools = getattr(registry, "_tools", None)
    if not isinstance(tools, dict):
        return rows
    for name in sorted(tools):
        tool = tools[name]
        short = _first_sentence(getattr(tool, "description", "") or "")
        rows.append({"name": name, "description": short})
    return rows


TG_TEXT_BUDGET = 3800            # Telegram's 4096 cap with room to spare


def render_tools_fit(rows: list[dict], t, *, lazy: bool = False) -> str:
    """The roster fitted under Telegram's message cap.

    With a long registry the full list would be truncated by the transport,
    hiding the later tools (the list is alphabetical). That looks like a
    tool that does not exist — so when the rendered roster exceeds the
    budget, keep the head line, a bounded slice of rows, and one honest
    "+N more — ask by name via tool_search" tail instead of a silent cut.
    """
    full = render_tools(rows, t, lazy=lazy)
    if len(full) <= TG_TEXT_BUDGET:
        return full
    head = _fmt(t, "tok.tools.head",
                "From the local tool registry — {n} tools, no model call:",
                n=len(rows))
    lines = [head]
    used = len(head) + 120
    shown = 0
    for r in rows:
        item = _fmt(t, "tok.tools.item", "- {name}: {desc}",
                    name=r["name"], desc=r["description"])
        if used + len(item) + 1 > TG_TEXT_BUDGET:
            break
        lines.append(item)
        used += len(item) + 1
        shown += 1
    rest = len(rows) - shown
    if rest > 0:
        lines.append(_fmt(t, "tok.tools.more",
                          "+{n} more — ask for one by name (tool_search)",
                          n=rest))
    if lazy:
        lines.append(_fmt(
            t, "tok.tools.lazy",
            "Ask for one by name and only its schema is loaded; a tool not "
            "listed above does not exist."))
    lines.append(_fmt(t, "tok.footer",
                      "(answered from local facts — no model call, no tokens)"))
    return "\n".join(lines)


def slot_rows(venues: list[str] | None = None) -> list[dict]:
    """Per-venue readiness + the MISSING slot NAMES (never a value)."""
    rows = []
    for row in exchanges.catalog():
        if venues and row.get("key") not in venues:
            continue
        rows.append({"key": row.get("key", ""), "label": row.get("label", ""),
                     "kind": row.get("kind", ""),
                     "configured": bool(row.get("configured")),
                     "missing": list(exchanges.missing_slots(row["key"]))
                     if row.get("auth") == "key" else [],
                     "reason": str(row.get("reason") or "")[:160]})
    return rows


def usage_facts() -> dict:
    """Today's metered usage (UTC days, newest first). Never raises."""
    try:
        from . import meter
        doc = meter.read(days=1)
    except Exception:                              # noqa: BLE001 — facts only
        return {"available": False, "reason": "error"}
    if not isinstance(doc, dict) or not doc.get("available"):
        return {"available": False,
                "reason": str((doc or {}).get("reason") or "inactive")}
    return {"available": True,
            "requests": int(doc.get("requests") or 0),
            "in_tokens": int(doc.get("in_tokens") or 0),
            "out_tokens": int(doc.get("out_tokens") or 0),
            "cached": doc.get("cached"),
            "day": (doc.get("days") or [""])[-1]}


def _tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.0f}k"
    return str(n)


def _fmt(t, key: str, fallback: str, **kw) -> str:
    """Render through the caller's locale callable, fail-soft to English."""
    try:
        out = t(key, **kw)
    except Exception:                              # noqa: BLE001 — never fail
        out = None
    if not isinstance(out, str) or not out or out == key:
        try:
            return fallback.format(**kw)
        except (KeyError, IndexError, ValueError):
            return fallback
    return out


def render_tools(rows: list[dict], t, *, lazy: bool = False) -> str:
    head = _fmt(t, "tok.tools.head",
                "From the local tool registry — {n} tools, no model call:",
                n=len(rows))
    lines = [head]
    lines.extend(_fmt(t, "tok.tools.item", "- {name}: {desc}",
                      name=r["name"], desc=r["description"]) for r in rows)
    if lazy:
        lines.append(_fmt(
            t, "tok.tools.lazy",
            "Ask for one by name and only its schema is loaded; a tool not "
            "listed above does not exist."))
    lines.append(_fmt(t, "tok.footer",
                      "(answered from local facts — no model call, no tokens)"))
    return "\n".join(lines)


def render_slots(rows: list[dict], t) -> str:
    lines = [_fmt(t, "tok.slots.head",
                  "Credential slots — presence only, never a value:")]
    for r in rows:
        if r["configured"]:
            lines.append(_fmt(t, "tok.slots.ready", "- {venue}: ready",
                              venue=r["label"]))
        elif r["missing"]:
            lines.append(_fmt(t, "tok.slots.missing",
                              "- {venue}: NOT configured — set {slots}",
                              venue=r["label"], slots=", ".join(r["missing"])))
        else:
            lines.append(_fmt(t, "tok.slots.other",
                              "- {venue}: unreachable for now", venue=r["label"]))
    lines.append(_fmt(t, "tok.slots.tail",
                      "Add slots in the console Secrets panel (or secrets.env), "
                      "then ask again and I will read the live data."))
    lines.append(_fmt(t, "tok.footer",
                      "(answered from local facts — no model call, no tokens)"))
    return "\n".join(lines)


def render_runtime(version: str, model: str, t) -> str:
    lines = [_fmt(t, "tok.runtime.line",
                  "Version {version} · model {model} · service running",
                  version=version or "?", model=model or "?"),
             _fmt(t, "tok.footer",
                  "(answered from local facts — no model call, no tokens)")]
    return "\n".join(lines)


def render_usage(facts: dict, t) -> str:
    if not facts.get("available"):
        lines = [_fmt(t, "tok.usage.none",
                      "No usage is being recorded right now (meter {why}) — "
                      "nothing to report, and I will not guess.",
                      why=facts.get("reason") or "unavailable")]
    else:
        lines = [_fmt(t, "tok.usage.line",
                      "Today (UTC {day}): {requests} model calls · "
                      "{in_tok} input tokens · {out_tok} output tokens",
                      day=facts.get("day") or "", requests=facts.get("requests", 0),
                      in_tok=_tokens(facts.get("in_tokens") or 0),
                      out_tok=_tokens(facts.get("out_tokens") or 0))]
    lines.append(_fmt(t, "tok.footer",
                      "(answered from local facts — no model call, no tokens)"))
    return "\n".join(lines)


def try_answer(text: object, *, registry=None, version: str = "",
               model: str = "", t=None, block: object = None) -> dict | None:
    """The zero-token lane. {"kind", "text"} when the message is a state
    question this module can answer from local facts, else None.

    `t(key, **kw)` renders user-visible strings (the caller's locale); a
    missing/raising callable falls back to the English templates below.
    `registry` is only read (`.names()`/`_tools`) — nothing is written."""
    req = classify(text, block=block)
    if req is None:
        return None
    t = t if callable(t) else (lambda key, **kw: None)   # noqa: E731
    kind = req["kind"]
    cfg = safe_config(block)[0]
    if kind == "tools":
        rows = tool_rows(registry)
        if not rows:                     # no registry = no honest roster
            return None
        body = render_tools_fit(rows, t, lazy=bool(cfg["lazy_tools"]))
    elif kind == "slots":
        rows = slot_rows(req["venues"] or None)
        if not rows:
            return None
        if req["venues"] and req.get("live"):
            # A live read (balance/orders): answer ONLY when a named venue is
            # genuinely missing its slots — that is the free half of the
            # question. A configured venue needs the real API, so the model
            # (and its tool) owns that turn.
            if all(r["configured"] for r in rows):
                return None
        body = render_slots(rows, t)
    elif kind == "runtime":
        if not version and not model:
            return None
        body = render_runtime(version, model, t)
    elif kind == "usage":
        body = render_usage(usage_facts(), t)
    else:                                # unreachable: KINDS is closed
        return None
    _note(kind)
    return {"kind": kind, "text": body}


# ----------------------------------------------------------------- digest ---
RULE_LINE = ("rule: answer from these facts; spend tool calls only on LIVE "
             "data (prices, balances, files) or an action")


def digest(*, registry=None, roster: bool = False, version: str = "",
           model: str = "", usage: dict | None = None,
           rows: list[dict] | None = None) -> str:
    """The bounded capability block for the system stack (design §4).

    Facts first, roster last, one rule line. `roster=True` (lazy mode) adds
    every tool name with its one-line description, because the schemas no
    longer carry them; with schemas loaded the roster is omitted — it would
    only duplicate the wire."""
    lines = ["[product] capability snapshot (local facts — never probe these "
             "with tools):"]
    venue_rows = rows if rows is not None else slot_rows()
    cex = [r for r in venue_rows if r.get("kind") == "cex"]
    if cex:
        ready = [r["label"] for r in cex if r["configured"]]
        missing = [f"{r['label']} (set {', '.join(r['missing'])})"
                   for r in cex if not r["configured"] and r["missing"]]
        parts = []
        if ready:
            parts.append("ready: " + ", ".join(ready))
        if missing:
            parts.append("NOT configured: " + "; ".join(missing))
        lines.append("exchanges: " + (" · ".join(parts) if parts else "none"))
    public = [r["label"] for r in venue_rows if r.get("kind") == "chain"]
    if public:
        lines.append("keyless public sources: " + ", ".join(public))
    if version or model:
        lines.append(f"runtime: version {version or '?'} · model {model or '?'}")
    use = usage if usage is not None else usage_facts()
    if isinstance(use, dict) and use.get("available"):
        lines.append("usage today (UTC): "
                     f"{int(use.get('requests') or 0)} model calls · "
                     f"{_tokens(int(use.get('in_tokens') or 0))} input · "
                     f"{_tokens(int(use.get('out_tokens') or 0))} output")
    lines.append(RULE_LINE)
    if roster:
        tool_rows_ = tool_rows(registry)
        if tool_rows_:
            head = (f"tools ({len(tool_rows_)}; call tool_search "
                    '{"names": [...]} to load a schema, then call it):')
            lines.append(head)
            for r in tool_rows_[:DIGEST_ROSTER_CAP]:
                lines.append(f"  {r['name']}: {r['description'][:100]}")
            extra = len(tool_rows_) - DIGEST_ROSTER_CAP
            if extra > 0:
                lines.append(f"  (+{extra} more, same rule)")
    return "\n".join(lines)


# ------------------------------------------------------------ lazy schemas ---
def arm_lazy(registry, block: object = None) -> dict:
    """Switch `registry` into two-stage mode for ONE turn.

    Returns the state to hand back to disarm_lazy(): {"armed": bool, ...}.
    A registry at or below `lazy_min_tools` is left fully advertised — a small
    install pays nothing for this car, and `armed` says so honestly."""
    cfg = safe_config(block)[0]
    names = []
    try:
        names = list(registry.names())
    except Exception:                              # noqa: BLE001 — never fail
        return {"armed": False, "why": "no_registry"}
    if not cfg["lazy_tools"]:
        return {"armed": False, "why": "off"}
    if len(names) <= int(cfg["lazy_min_tools"]):
        return {"armed": False, "why": "small", "total": len(names)}
    core = [n for n in LAZY_CORE if n in names]
    setter = getattr(registry, "set_lazy", None)
    if not callable(setter):
        return {"armed": False, "why": "unsupported"}
    setter(True, core)
    return {"armed": True, "core": len(core), "total": len(names)}


def disarm_lazy(registry, state: object) -> None:
    """Undo arm_lazy (idempotent, never raises)."""
    if not isinstance(state, dict) or not state.get("armed"):
        return
    clear = getattr(registry, "clear_lazy", None)
    if callable(clear):
        try:
            clear()
        except Exception:                          # noqa: BLE001 — teardown
            pass


def tool_search_payload(registry, names, *, limit: int = TOOL_SEARCH_MAX,
                        cap: int = TOOL_SEARCH_CHARS) -> str:
    """`tool_search`'s answer: the requested tools' full schemas as text.

    Bounded twice (name count, characters) because a model that asks for
    everything must not buy back the payload lazy mode just saved. Unknown
    names are reported honestly, never silently ignored."""
    import json
    wanted: list[str] = []
    for raw in (names if isinstance(names, (list, tuple)) else [names]):
        if isinstance(raw, str) and raw.strip() and raw.strip() not in wanted:
            wanted.append(raw.strip())
    if not wanted:
        return "ERROR: tool_search needs names=[...]"
    tools = getattr(registry, "_tools", {}) or {}
    known, unknown = [], []
    for n in wanted:
        (known if n in tools else unknown).append(n)
    take = known[:limit]
    skipped = known[limit:]
    enabled = []
    enabler = getattr(registry, "enable", None)
    if callable(enabler):
        try:
            enabled = enabler(take)
        except Exception:                          # noqa: BLE001 — never fail
            enabled = []
    blocks = []
    for n in take:
        t = tools[n]
        blocks.append(json.dumps(
            {"type": "function",
             "function": {"name": t.name, "description": t.description,
                          "parameters": t.parameters}}, ensure_ascii=False))
    body = "\n".join(blocks)
    if len(body) > cap:
        body = body[:cap] + "\n…truncated (ask for fewer names)"
    head = (f"loaded {len(take)} tool schema(s)"
            + (f" (newly enabled: {', '.join(enabled)})" if enabled else ""))
    tail = ""
    if skipped:
        tail += f"\nnot loaded this call: {', '.join(skipped)}"
    if unknown:
        tail += f"\nunknown tool(s): {', '.join(unknown)}"
    return head + "\n" + body + tail
