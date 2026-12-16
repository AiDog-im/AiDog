"""mycore.home — show what the house says right now, and change nothing (HOME-1).

Source of the requirement: the smart-home survey in the owner-only vault
(`docs/research/miloco_smart_home_survey.md` — not shipped). Home Assistant is
the one hub a normal person already has: it aggregates lights, locks, climate,
energy, presence and the vendor bridges behind them. What the survey said we
should NOT copy is the always-on part — a camera watcher that reads every frame
burns a budget whether or not anybody asked a question.

So this module is the other half of that ruling: **on demand, read only**.

  * ONE endpoint. `GET <base_url>/api/states` with a Bearer token from the
    `HA_TOKEN` slot. That is the whole integration surface. There is no service
    call and no write verb anywhere in this file (the core suite reads a
    syntax tree of this source and refuses one, so the rule cannot rot into a
    comment), because turning a light on is an action, and actions belong
    behind the approval gate rather than behind a settings page.
  * ONE request per look. A read is a page load, not a poller: nothing here
    caches, schedules, or runs in the background. The masthead number of the
    survey (a single camera ~11M tokens/day) exists precisely because the
    always-on version is expensive; asking once costs one local HTTP call.
  * FIVE fields per entity and no more: `entity_id`, a display name, `state`,
    a unit, and when it last changed. Attributes are NOT passed through — a
    Home Assistant attribute bag can carry a camera URL with a token inside it,
    and a console that shows "everything the hub said" is a console that leaks
    what it shows. Only `friendly_name` and `unit_of_measurement` are read.
  * HONEST STATES. `off` (the switch), `unconfigured` (no address / no token),
    `unauth` (the token was refused), `unreachable` (the machine could not
    reach it — the exception CLASS name only, never the URL's query or the
    token), `ok`, and `unknown` (something answered, but not a state list).
    A missing reading is never painted as `0`.

Two more facts worth stating, because they are choices rather than accidents:

  * a LAN address is EXPECTED here. Home Assistant usually lives at
    `http://homeassistant.local:8123` or an RFC1918 address, so the private-
    address refusal that guards the agent's general `http_fetch` tool does not
    apply: the owner typed this address into their own settings file, and the
    only party it points at is their own house.
  * the token never leaves this module. It is read from the slot, put in one
    request header, and never returned, logged, or embedded in a sentence. Error
    text names the SLOT (`HA_TOKEN`), never the value.

English-only source (repo i18n policy); the sentences a person reads live in
the locale packs under `home.*`.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile settings seam)
from . import envslots  # noqa: E402  (E2: the one store reader)

TOKEN_SLOT = "HA_TOKEN"
ENTITY_PATH = "/api/states"

TIMEOUT_S = 6.0
MAX_BODY = 4 * 1024 * 1024          # bytes read from one answer, hard stop
MAX_ENTITIES = 200                  # ceiling for one look, whatever is stored
DEFAULT_MAX = 60                    # what fits on a screen without scrolling
MAX_URL = 200
EID_MAX = 120
NAME_MAX = 80
STATE_MAX = 40
UNIT_MAX = 24
CHANGED_MAX = 40
TOOL_ROWS = 20                      # rows one tool call prints by default

# Shipped block: OFF with no address. A card that reads a house nobody pointed
# it at would be a card that guesses.
DEFAULT_SETTINGS: dict = {"enabled": False, "base_url": "",
                          "max_entities": DEFAULT_MAX}
SETTINGS_KEYS: tuple[str, ...] = tuple(DEFAULT_SETTINGS)

# The six answers `read_states` can give. A closed vocabulary so the console
# never has to invent a word for a shape it does not know.
READ_STATES: tuple[str, ...] = ("off", "unconfigured", "unauth",
                               "unreachable", "ok", "unknown")

URL_RE = re.compile(r"^https?://", re.IGNORECASE)


# --------------------------------------------------------------- settings ---
def _clean_url(raw: str) -> str:
    """One stored address -> the address this module will dial, or "".

    Strips whitespace and a trailing slash (Home Assistant serves
    `<base>/api/states`, so a doubled slash is a 404 nobody can explain), and
    refuses a URL that cannot be dialled honestly: no scheme, credentials
    embedded in it, a query or a fragment. Refusing is a sentence in the
    console; silently repairing is a 404 later."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if len(text) > MAX_URL:
        return ""
    if not URL_RE.match(text):
        return ""
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https"):
        return ""
    if not parts.netloc or not parts.hostname:
        return ""
    if parts.username or parts.password:
        return ""
    if parts.query or parts.fragment:
        return ""
    return text.rstrip("/")


def parse_base(raw: object) -> tuple[str, str]:
    """`home.base_url` -> (usable address, why not). Pure."""
    if not isinstance(raw, str):
        return "", "home.base_url must be a string"
    if not str(raw).strip():
        return "", ""
    url = _clean_url(raw)
    if not url:
        return ("", "home.base_url must look like http://homeassistant.local:8123 "
                    "(http or https, a host, no login inside the address, no "
                    "query string)")
    return url, ""


def settings_block(raw: object) -> tuple[dict, str]:
    """The settings `home` block -> (clean block, refusal text).

    Same contract as every other block in this product: object shape, known
    keys only, and a value that cannot be a boolean is a typo rather than a
    switch quietly switching itself on."""
    clean = dict(DEFAULT_SETTINGS)
    if raw is None:
        return clean, ""
    if not isinstance(raw, dict):
        return dict(DEFAULT_SETTINGS), "home must be an object"
    unknown = sorted(set(raw) - set(SETTINGS_KEYS))
    if unknown:
        return dict(DEFAULT_SETTINGS), "unknown home key: " + ", ".join(unknown)
    if "enabled" in raw:
        val = raw["enabled"]
        if isinstance(val, bool):
            clean["enabled"] = val
        elif isinstance(val, str) and val.strip().lower() in ("true", "false"):
            clean["enabled"] = val.strip().lower() == "true"
        else:
            return dict(DEFAULT_SETTINGS), "home.enabled must be true or false"
    if "base_url" in raw:
        url, why = parse_base(raw["base_url"])
        if why:
            return dict(DEFAULT_SETTINGS), why
        clean["base_url"] = url
    if "max_entities" in raw:
        val = raw["max_entities"]
        if isinstance(val, bool) or not isinstance(val, int):
            return (dict(DEFAULT_SETTINGS),
                    "home.max_entities must be a whole number")
        if val < 1 or val > MAX_ENTITIES:
            return (dict(DEFAULT_SETTINGS),
                    f"home.max_entities must be between 1 and {MAX_ENTITIES}")
        clean["max_entities"] = val
    return clean, ""


def live_settings(repo: Path | None = None) -> tuple[dict, str]:
    """The block as this machine stores it. An unreadable file is an error
    string, never a crash: a read face must answer something."""
    try:
        doc = json.loads(pp.settings_path(repo or REPO).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULT_SETTINGS), "unreadable settings"
    raw = doc.get("home") if isinstance(doc, dict) else None
    return settings_block(raw)


def _slot(name: str) -> str:
    """Own-line slot read (channels._slot style): process env first, then the
    one secrets store. The value is for one request header only — never
    surfaced, never logged."""
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        repo = Path(__file__).resolve().parent.parent
        text = envslots.secrets_text(pp.secrets_path(repo))
    except OSError:
        return ""
    m = re.search(rf"(?m)^{re.escape(name)}=(\S[^\r\n]*)$", text)
    return m.group(1).strip() if m else ""


# -------------------------------------------------------------- transport ---
def _http_get(url: str, headers: dict, timeout: float = TIMEOUT_S
              ) -> tuple[int, str]:
    """One token-bearing GET -> (status, body text).

    The origin-locked opener is `mycore.netguard`'s: a credential header may
    only follow a redirect inside the origin it was addressed to, so a hostile
    answer cannot walk the token to another host. Transport failures raise and
    the caller names the exception class — never the URL."""
    from . import netguard  # local import: keep this module importable alone
    req = urllib.request.Request(url, method="GET")
    for key, value in headers.items():
        req.add_header(key, value)
    opener = netguard.origin_lock_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(MAX_BODY + 1)
            status = int(getattr(resp, "status", 200) or 200)
    except urllib.error.HTTPError as e:
        try:
            snippet = e.read(MAX_BODY + 1)
        except OSError:
            snippet = b""
        return int(e.code), snippet.decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise
    return status, body.decode("utf-8", "replace")


# ------------------------------------------------------------------ parse ---
def _text(value: object, cap: int) -> str:
    """One printable field, bounded. Never repr(), never a dict dump."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    text = str(value).strip()
    if not text:
        return ""
    text = " ".join(text.split())
    return text[:cap]


def parse_states(raw: object, limit: int = DEFAULT_MAX
                 ) -> tuple[list | None, int, str]:
    """A `/api/states` answer -> (rows, total, why not).

    `rows` is None when the answer was not a state list at all (the caller
    reports `unknown`); otherwise it holds at most `limit` rows and `total` is
    how many usable entities the hub really reported, so a truncated look can
    say so instead of implying the house is small."""
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", "replace")
    if not isinstance(raw, str):
        return None, 0, "the answer was not text"
    if len(raw.encode("utf-8", "replace")) > MAX_BODY:
        return None, 0, "the answer was too large"
    try:
        doc = json.loads(raw)
    except ValueError:
        return None, 0, "the answer was not JSON"
    if not isinstance(doc, list):
        return None, 0, "the answer was not a state list"
    cap = max(1, min(int(limit or DEFAULT_MAX), MAX_ENTITIES))
    rows: list[dict] = []
    total = 0
    for item in doc:
        if not isinstance(item, dict):
            continue
        eid = _text(item.get("entity_id"), EID_MAX)
        if not eid:
            continue
        total += 1
        if len(rows) >= cap:
            continue                      # keep counting: the total is a fact
        attrs = item.get("attributes")
        attrs = attrs if isinstance(attrs, dict) else {}
        rows.append({"entity_id": eid,
                     "name": _text(attrs.get("friendly_name"), NAME_MAX) or eid,
                     "state": _text(item.get("state"), STATE_MAX),
                     "unit": _text(attrs.get("unit_of_measurement"), UNIT_MAX),
                     "changed": _text(item.get("last_changed"), CHANGED_MAX)})
    return rows, total, ""


# ------------------------------------------------------------ the one read ---
def read_states(settings: object = None, *, fetch=None, token: str | None = None,
                repo: Path | None = None) -> dict:
    """Read the house once -> the read model a console may show.

    `settings` is the raw `home` block (None = this machine's file); `fetch`
    is the transport `(url, headers) -> (status, body)` and exists so the whole
    state machine is testable with zero network; `token` overrides the slot for
    the same reason (a test never touches a real credential)."""
    raw_block = settings if settings is not None else live_settings(repo)[0]
    clean, err = settings_block(raw_block)
    model: dict = {"enabled": clean["enabled"], "state": "off", "missing": [],
                   "entities": [], "count": None, "truncated": False,
                   "max_entities": clean["max_entities"], "reason": "",
                   "base_url": clean["base_url"]}
    if not clean["enabled"]:
        return model
    base, _why = parse_base(clean["base_url"])
    tok = token if token is not None else _slot(TOKEN_SLOT)
    missing = []
    if not base:
        missing.append("base_url")
    if not tok:
        missing.append(TOKEN_SLOT)
    model["missing"] = missing
    if missing:
        model["state"] = "unconfigured"
        model["reason"] = err
        return model
    getter = fetch or _http_get
    headers = {"Authorization": "Bearer " + tok,
               "Accept": "application/json",
               "User-Agent": "aidog-home/1"}
    try:
        status, body = getter(base + ENTITY_PATH, headers)
    except Exception as e:  # noqa: BLE001 — a read face never raises
        model["state"] = "unreachable"
        model["reason"] = type(e).__name__
        return model
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = 0
    if status in (401, 403):
        model["state"] = "unauth"
        model["reason"] = "the token was refused"
        return model
    if status != 200:
        model["state"] = "unknown"
        model["reason"] = f"HTTP {status}" if status else "no answer"
        return model
    rows, total, why = parse_states(body, clean["max_entities"])
    if rows is None:
        model["state"] = "unknown"
        model["reason"] = why
        return model
    model.update({"state": "ok", "entities": rows, "count": total,
                  "truncated": total > len(rows)})
    return model


# ----------------------------------------------------- the other home (hint) ---
def other_urls(repo: Path | None = None) -> list[str]:
    """Home Assistant addresses the SENSE board already reads.

    A person who set up a `home` source in `mycore.sniff` has typed this
    address once already. This function reads that configuration (never
    writes it, never inherits it silently) so the card can SAY the two agree —
    or that they point at different houses, which is exactly the kind of drift
    a second form would otherwise hide."""
    try:
        from . import sniff  # local import: optional path, fail-soft
        cfg = sniff.parse_config(sniff.settings_block(repo), strict_rules=False)
    except Exception:  # noqa: BLE001 — a hint is never worth a 500
        return []
    out: list[str] = []
    for src in cfg.get("sources") or []:
        if not isinstance(src, dict) or src.get("kind") != "home":
            continue
        url = _clean_url(src.get("url"))
        if url:
            out.append(url)
    return out


# ------------------------------------------------------------------ render ---
_STATE_WORDS = {"off": "off \u2014 nothing is read",
                "unconfigured": "not set up yet",
                "unauth": "the token was refused",
                "unreachable": "the hub could not be reached",
                "ok": "ok",
                "unknown": "the answer was not understood"}


def render_text(model: dict | None) -> str:
    """The CLI's whole answer: a sentence, then the rows a person asked for."""
    if not isinstance(model, dict):
        return "home: no answer"
    state = str(model.get("state") or "unknown")
    head = "home: " + _STATE_WORDS.get(state, state)
    if state == "unconfigured":
        head += " (missing: " + ", ".join(model.get("missing") or []) + ")"
    elif state == "ok":
        shown = len(model.get("entities") or [])
        total = model.get("count")
        head += (f" \u2014 {shown} of {total} entities"
                 if isinstance(total, int) else f" \u2014 {shown} entities")
        if model.get("truncated"):
            head += " (the rest are not hidden, they do not fit here)"
    elif model.get("reason"):
        head += " (" + str(model["reason"]) + ")"
    if model.get("base_url"):
        head += " \u00b7 " + str(model["base_url"])
    lines = [head]
    for row in model.get("entities") or []:
        unit = (" " + str(row.get("unit"))) if row.get("unit") else ""
        lines.append(f"  {row.get('entity_id')}  {row.get('state')}{unit}"
                     f"  \u2014 {row.get('name')}")
    return "\n".join(lines)


# --------------------------------------------------------------- the tool ---
class HomeOff(Exception):
    """`settings.home.enabled` is false — reading the house is an owner act.

    Raised by `tool_report()` so no importer (this tool, a skill, a subagent)
    can read a house the owner never pointed at. Mirrors `eyes.EyesOff`: the
    permission lives in the module, not in the caller."""


def _rows_cap(limit: object, ceiling: int) -> int:
    """A row bound that cannot be talked up: junk falls back, and the stored
    `max_entities` is the ceiling for BOTH the page and one tool answer."""
    try:
        n = int(limit)                # type: ignore[arg-type]
    except (TypeError, ValueError):
        return min(TOOL_ROWS, ceiling)
    if isinstance(limit, bool) or n < 1:
        return min(TOOL_ROWS, ceiling)
    return max(1, min(n, ceiling))


def tool_report(limit: object = None, match: object = None, *,
                fetch=None, token: str | None = None,
                cfg: dict | None = None) -> str:
    """The `home` tool's whole answer (car HOME-2).

    Shape: the same sentence the CLI prints (what the house said, how much of
    it fits, and which hub), then one line per entity — and a line that NAMES
    the filter and the cut, because a short list that does not say it was cut
    reads as the whole house.

    `match` filters on entity id and display name, case-insensitively. A filter
    that matches nothing is a sentence, not an empty answer: "no entity matches
    'garage'" and "your house has nothing" are different facts."""
    if cfg is None:
        cfg, _err = live_settings()
    block, _bad = settings_block(cfg if isinstance(cfg, dict) else {})
    if not block.get("enabled"):
        raise HomeOff(
            "the house is off — reading it is the owner's decision: turn on "
            "'let the dog read my home's state' in Settings → Home, then "
            "save. Nothing was read.")
    model = read_states(block, fetch=fetch, token=token)
    rows = list(model.get("entities") or [])
    needle = str(match if match is not None else "").strip().casefold()
    if needle:
        rows = [r for r in rows
                if needle in str(r.get("entity_id") or "").casefold()
                or needle in str(r.get("name") or "").casefold()]
    cap = _rows_cap(limit, int(block.get("max_entities") or DEFAULT_MAX))
    page = dict(model)
    page["entities"] = rows[:cap]
    text = render_text(page)
    state = str(model.get("state") or "")
    if needle:
        if not rows and state == "ok":
            return (text + f"\n  no entity matches '{match}' — "
                    f"{model.get('count')} entities were read, none by that "
                    f"name")
        text += (f"\n  filtered to '{match}': {len(rows)} match")
    if len(rows) > cap:
        text += (f"\n  only {cap} rows are printed — ask again with a "
                 f"larger limit or a narrower match")
    return text


# --------------------------------------------------------------------- cli ---
def _cli(argv: list[str] | None = None) -> int:
    """`python3 -m mycore.home {check|states}`.

    `check` answers one line (is it set up, is the hub reachable, is the token
    accepted). `states` prints the same rows the console shows. Neither command
    can write anything anywhere."""
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m mycore.home", add_help=True)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("check", help="one line: is the house readable")
    st = sub.add_parser("states", help="print the entities this hub reports")
    st.add_argument("--limit", type=int, default=DEFAULT_MAX)
    args = ap.parse_args(argv)
    if args.cmd == "states":
        cfg, _err = live_settings()
        cfg = dict(cfg)
        if args.limit:
            cfg["max_entities"] = max(1, min(int(args.limit), MAX_ENTITIES))
        print(render_text(read_states(cfg)))
        return 0
    cfg, err = live_settings()
    model = read_states(cfg)
    print(f"home: {'on' if cfg.get('enabled') else 'off'}"
          + (f" ({err})" if err else ""))
    print(f"address: {cfg.get('base_url') or 'not set'}")
    print(f"token slot: {TOKEN_SLOT} "
          + ("set" if _slot(TOKEN_SLOT) else "not set"))
    print(f"read: {render_text(model).splitlines()[0] if model else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
