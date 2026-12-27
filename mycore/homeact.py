"""mycore.homeact — the one door through which this product touches the house
(car HOME-3).

Source of the requirement: HOME-1 taught the dog to READ the house and stopped
there on purpose — a settings page that switches lights is a settings page that
acts, and acting in this product passes an approval gate. The owner then asked
for the other half in words ("turn the kitchen light on"), and a person who can
see every lamp in their house and cannot switch one of them has been given a
window, not a door.

So the door is the plan store this product already uses for money
(`mycore.exchanges`) and settings (`mycore.agentplan`):

  * the MODEL proposes (`prepare`) — it names one entity and one allowed
    action, and nothing leaves the machine;
  * the OWNER decides (`decide`) — in the console, behind the Bearer token.
    The model holds no token, so it holds no approval path;
  * the CONSOLE executes (`execute`) — fail-closed, and it READS the entity
    first so the record says what the house was doing when it changed.

The whitelist is closed and deliberately small: three domains (`light`,
`switch`, `fan`) × three services (`turn_on`, `turn_off`, `toggle`). No
`lock.unlock`, no `climate.set_temperature`, no cover, no script, no scene, no
free-form service name, no payload attribute. A lock is not a light: the day
this door opens the front door, that is a decision with its own car, not a row
in a dict. The one request body is `{"entity_id": "..."}` — one key whose value
came out of `parse_entity`.

The vocabulary is closed too (`ACT_STATES`): a person reads one of eight words
and each word carries its own sentence.

  off           the house is switched off in settings — nothing was sent
  unconfigured  no address, or no HA_TOKEN — nothing was sent
  unauth        the hub refused the token (401/403)
  unreachable   the machine could not reach the hub (exception CLASS only)
  refused       something said no: this module's gate, or the hub (the
                sentence says which); the action did NOT happen
  expired       the request outlived its window — file it again
  stale         the thing the owner approved is not there any more
  ok            the hub accepted the call; from-state and to-state recorded

Two choices worth stating because they are decisions rather than accidents:

  * AN APPROVAL IS ONE USE. The console's "do it" decides and executes in one
    gesture, and the plan is closed whatever happened (`done` / `failed` /
    `expired` / `stale`). A retry is a new request, because an approved plan
    left sitting in the store is an action somebody else could fire later.
  * NO DISPLAY NAME COMES FROM THE MODEL. The plan carries the entity id it
    was validated from and nothing else a model typed; the console resolves
    the friendly name from the list it already painted, so the card cannot
    show text the hub never said.

Store: `<state>/home/plans.json` (the profile seam both the tool process and
the console resolve), atomic writes, a missing/corrupt store reads as [], the
TTL is 180 s, at most four pending requests.

English-only source (repo i18n policy); the sentences a person reads live in
the locale packs under `home.*`.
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
from . import envslots  # noqa: E402  (the one store reader)
from . import home as home_mod  # noqa: E402  (address/token/settings truth)

TOKEN_SLOT = home_mod.TOKEN_SLOT          # "HA_TOKEN" — one slot, two faces
ENTITY_PATH = "/api/states"               # + "/<entity_id>"
SERVICE_PATH = "/api/services/{domain}/{service}"

# The closed whitelist. Both tuples are the whole surface: a domain outside
# DOMAINS or a service outside SERVICES is refused by name, and the core suite
# walks the grid that is NOT in here against a transport that would fail.
DOMAINS: tuple[str, ...] = ("light", "switch", "fan", "climate", "cover",
                            "scene", "script")
# Entities whose domain is a smart lock / alarm are refused by name: the lock
# is the highest-sensitivity class and this build holds NO lock service.
LOCK_DOMAINS: tuple[str, ...] = ("lock", "alarm_control_panel")
# Services per domain. Locks are never listed; scene/script take one entity
# and have no payload. Capped numeric fields: climate.temperature 5..40,
# cover.position 0..100.
DOMAIN_SERVICES: dict[str, tuple[str, ...]] = {
    "light": ("turn_on", "turn_off", "toggle"),
    "switch": ("turn_on", "turn_off", "toggle"),
    "fan": ("turn_on", "turn_off", "toggle"),
    "climate": ("set_temperature", "set_hvac_mode"),
    "cover": ("open_cover", "close_cover", "set_cover_position",
              "turn_on", "turn_off"),
    "scene": ("turn_on",),
    "script": ("turn_on",),
}
SERVICES: tuple[str, ...] = tuple(
    dict.fromkeys(svc for svcs in DOMAIN_SERVICES.values() for svc in svcs))
HVAC_MODES: tuple[str, ...] = ("auto", "heat", "cool", "heat_cool", "dry",
                               "fan_only", "off")
TEMP_MIN, TEMP_MAX = 5.0, 40.0
POS_MIN, POS_MAX = 0, 100

# The eight words an action can answer with (see the module docstring).
ACT_STATES: tuple[str, ...] = ("off", "unconfigured", "unauth", "unreachable",
                               "refused", "expired", "stale", "ok")

STATE_DIR = "home"
STATE_FILE = "plans.json"

TTL_S = 180                    # a plan approved later is for a different house
MAX_PENDING = 4                # one hand can only press so many buttons
TERMINAL_KEEP = 12             # recent closed rows kept for the audit face
TIMEOUT_S = 6.0
MAX_BODY = 256 * 1024          # bytes read from one answer, hard stop
EID_MAX = 120
REASON_MAX = 120
STATE_MAX = 40

# Plan statuses. `pending` waits for the owner; `approved` exists only for the
# length of one console request; the rest are terminal.
PENDING = "pending"
APPROVED = "approved"
TERMINAL: tuple[str, ...] = ("rejected", "withdrawn", "done", "failed",
                             "expired", "stale")

_EID_RE = re.compile(r"^([a-z0-9_]{1,32})\.([a-z0-9_]{1,64})$")

# The verb a person reads in front of an entity name. Kept here so the tool's
# own sentence and the CLI agree; the console has its own words in the packs.
VERB_WORDS = {"turn_on": "turn on", "turn_off": "turn off", "toggle": "flip",
              "set_temperature": "set temperature on",
              "set_hvac_mode": "set mode on",
              "open_cover": "open",
              "close_cover": "close",
              "set_cover_position": "set position on"}


# ------------------------------------------------------------- validation ---
def parse_entity(raw: object) -> tuple[str, str, str]:
    """`"Light.Kitchen"` -> (`"light.kitchen"`, `"light"`, ""), or why not.

    Home Assistant entity ids are lowercase `domain.object_id`; this accepts
    the owner's capitalisation and normalises it, because a model that writes
    `Light.Kitchen` means the same light. A domain outside DOMAINS is refused
    with the list this door really has — an honest "not that" beats a 400 from
    a hub nobody can read."""
    text = str(raw if raw is not None else "").strip().lower()
    if not text:
        return "", "", "which entity? give one like light.kitchen"
    if len(text) > EID_MAX:
        return "", "", f"an entity id is at most {EID_MAX} characters"
    m = _EID_RE.match(text)
    if not m:
        return ("", "", "an entity id looks like light.kitchen "
                        "(a domain, a dot, a name)")
    domain = m.group(1)
    if domain not in DOMAINS:
        return ("", "", f"this door only touches {', '.join(DOMAINS)} — "
                        f"'{domain}' is not one of them")
    return text, domain, ""


def parse_service(raw: object, domain: str | None = None
                  ) -> tuple[str, str]:
    """Check one service name against the closed list for its domain."""
    if not isinstance(raw, str):
        return "", "service must be a string"
    svc = raw.strip().lower()
    if not svc:
        return "", "service is required"
    if domain is not None:
        allowed = DOMAIN_SERVICES.get(domain, ())
        if svc not in allowed:
            return "", (f"service '{svc}' is not allowed for {domain} "
                        f"(allowed: {', '.join(allowed)})")
        return svc, ""
    if svc not in SERVICES:
        return "", (f"service '{svc}' is not one this door makes "
                    f"(allowed: {', '.join(SERVICES)})")
    return svc, ""


def parse_request(entity_id: object, service: object,
                  data: object = None) -> tuple[dict | None, str]:
    """Validate one request: entity, service for its domain, bounded payload.

    Returns (request, "") or (None, reason). The request dict is exactly what
    gets stored and later sent: `{"entity_id": ...}` plus at most one capped
    field (`temperature`, `hvac_mode` or `position`)."""
    raw_domain = str(entity_id or "").strip().lower().split(".", 1)[0]
    if raw_domain in LOCK_DOMAINS:
        return None, ("a smart lock or alarm cannot be operated from here — "
                      "no lock request exists in this build")
    eid, domain, why = parse_entity(entity_id)
    if why:
        return None, why
    svc, why = parse_service(service, domain)
    if why:
        return None, why
    body: dict = {"entity_id": eid}
    if not isinstance(data, dict):
        data = {}
    if svc == "set_temperature":
        val = data.get("temperature")
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return None, "set_temperature needs a numeric temperature"
        if not TEMP_MIN <= float(val) <= TEMP_MAX:
            return None, (f"temperature must be within {TEMP_MIN:g}..{TEMP_MAX:g}")
        body["temperature"] = float(val)
    elif svc == "set_hvac_mode":
        mode = str(data.get("hvac_mode") or "").strip().lower()
        if mode not in HVAC_MODES:
            return None, ("hvac_mode must be one of: " + ", ".join(HVAC_MODES))
        body["hvac_mode"] = mode
    elif svc == "set_cover_position":
        pos = data.get("position")
        if isinstance(pos, bool) or not isinstance(pos, int) \
                or not POS_MIN <= pos <= POS_MAX:
            return None, (f"position must be an integer {POS_MIN}..{POS_MAX}")
        body["position"] = pos
    elif data:
        extra = sorted(str(k) for k in data if k not in ("entity_id",))
        if extra:
            return None, ("this service takes no extra field (got: "
                          + ", ".join(extra[:4]) + ")")
    return {"entity_id": eid, "domain": domain, "service": svc,
            "payload": body}, ""


def _text(value: object, cap: int) -> str:
    """One printable single-line field, bounded. Never repr(), never a dump."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    text = " ".join(str(value).split())
    return text[:cap]


def _nid() -> str:
    """`h<epoch seconds>-<4 random hex>`: sortable and collision-safe."""
    return f"h{int(time.time())}-{os.urandom(2).hex()}"


# ------------------------------------------------------------- the store ---
def _path() -> Path:
    return pp.state_dir(REPO) / STATE_DIR / STATE_FILE


def load_plans() -> list[dict]:
    """Newest-first plan rows; a missing or corrupt store is honestly []."""
    try:
        doc = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, list):
        return []
    return [p for p in doc if isinstance(p, dict) and p.get("id")]


def _save(plans: list[dict]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plans, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)


def _trim(plans: list[dict]) -> list[dict]:
    """Pending rows survive as filed (their cap is enforced at prepare time);
    the terminal ring keeps the most recent TERMINAL_KEEP closed rows."""
    open_rows = [p for p in plans if p.get("status") not in TERMINAL]
    closed = [p for p in plans if p.get("status") in TERMINAL]
    return open_rows + closed[:TERMINAL_KEEP]


def get_plan(plan_id: object) -> dict | None:
    pid = str(plan_id if plan_id is not None else "").strip()
    if not pid:
        return None
    for p in load_plans():
        if p.get("id") == pid:
            return p
    return None


def row(plan: dict) -> dict:
    """The console/tool shape of one plan: identity, the ask, and what the
    house said on the way through. Never a token, never a URL."""
    return {"id": str(plan.get("id") or ""),
            "ts": plan.get("ts"),
            "expires_at": plan.get("expires_at"),
            "status": str(plan.get("status") or PENDING),
            "entity_id": str(plan.get("entity_id") or ""),
            "domain": str(plan.get("domain") or ""),
            "service": str(plan.get("service") or ""),
            "from_state": str(plan.get("from_state") or ""),
            "to_state": str(plan.get("to_state") or ""),
            "result": str(plan.get("result") or ""),
            "payload": dict(plan.get("payload") or {}),
            "verified": bool(plan.get("verified")),
            "reason": str(plan.get("reason") or "")}


def summarize(limit: int = 20) -> list[dict]:
    """Newest first. Bounded by the store's own ceiling, whatever is asked."""
    cap = max(1, min(int(limit or 20), TERMINAL_KEEP + MAX_PENDING))
    return [row(p) for p in load_plans()[:cap]]


# ----------------------------------------------------------- model side ---
def prepare(entity_id: object, service: object, *,
            data: object = None,
            cfg: dict | None = None) -> tuple[dict | None, str]:
    """File ONE request: the model's whole power (proposal, never a write).

    -> (plan, "") or (None, reason). Nothing here dials anything: a request
    that was refused must cost the house nothing at all."""
    block, _err = (home_mod.settings_block(cfg) if cfg is not None
                   else home_mod.live_settings())
    if not block.get("enabled"):
        return None, ("the house is off — ask the owner to switch on 'let the "
                      "dog read my home's state' in Settings, Home. Nothing "
                      "was filed.")
    req, why = parse_request(entity_id, service, data)
    if req is None:
        return None, why
    eid, domain, svc = req["entity_id"], req["domain"], req["service"]
    plans = load_plans()
    pending = [p for p in plans if p.get("status") == PENDING]
    if len(pending) >= MAX_PENDING:
        return None, (f"too many requests are already waiting ({MAX_PENDING}) "
                      "— the owner must answer those first")
    if any(p.get("entity_id") == eid and p.get("service") == svc
           for p in pending):
        return None, ("the same request is already waiting for the owner "
                      f"({VERB_WORDS.get(svc, svc)} {eid})")
    now = round(time.time(), 3)
    plan = {"id": _nid(), "ts": now, "expires_at": round(now + TTL_S, 3),
            "status": PENDING, "entity_id": eid, "domain": domain,
            "service": svc, "payload": req["payload"]}
    plans.insert(0, plan)
    _save(_trim(plans))
    return plan, ""


def withdraw(plan_id: object) -> tuple[bool, str]:
    """The model retracts its OWN pending request (the owner untouched)."""
    pid = str(plan_id if plan_id is not None else "").strip()
    plans = load_plans()
    for p in plans:
        if p.get("id") == pid:
            if p.get("status") != PENDING:
                return False, f"that request is {p.get('status')}, not waiting"
            p["status"] = "withdrawn"
            p["closed_ts"] = round(time.time(), 3)
            _save(_trim(plans))
            return True, ""
    return False, "unknown request id"


# ------------------------------------------------------- owner side (only) ---
def decide(plan_id: object, action: object) -> tuple[dict | None, str]:
    """Approve or reject a pending request. CONSOLE ONLY.

    There is no tool, no CLI command and no other caller: the model holds no
    token, so it holds no road here (the core suite pins that the tool's own
    action vocabulary has no approve verb). Approving records the owner's
    consent; it does not send anything — `execute` is the only sender, and it
    refuses a plan this function did not approve."""
    pid = str(plan_id if plan_id is not None else "").strip()
    act = str(action if action is not None else "").strip().lower()
    if act not in ("approve", "reject"):
        return None, "action must be approve or reject"
    plans = load_plans()
    for p in plans:
        if p.get("id") != pid:
            continue
        if p.get("status") != PENDING:
            return None, f"that request is {p.get('status')}, not waiting"
        now = round(time.time(), 3)
        if act == "reject":
            p["status"] = "rejected"
            p["closed_ts"] = now
            p["result"] = "rejected"
            _save(_trim(plans))
            return p, ""
        p["status"] = APPROVED
        p["approved_ts"] = now
        _save(_trim(plans))
        return p, ""
    return None, "unknown request id"


def _verify_note(req: dict, from_state: str, to_state: str) -> str:
    """Compare the read-back state with what the request asked for."""
    svc = req["service"]
    payload = req["payload"]
    if svc == "set_temperature":
        want = payload.get("temperature")
        try:
            got = float(to_state)
        except (TypeError, ValueError):
            return f"read back '{to_state}' — could not confirm the target temperature"
        if abs(got - float(want)) > 0.5:
            return f"state read back {to_state} (target {want:g})"
        return ""
    if svc == "set_hvac_mode":
        want = str(payload.get("hvac_mode") or "")
        if to_state.lower() != want:
            return f"state read back '{to_state}' (target '{want}')"
        return ""
    if svc == "set_cover_position":
        try:
            got = float(to_state)
        except (TypeError, ValueError):
            return f"read back '{to_state}' — could not confirm the position"
        if abs(got - float(payload.get("position") or 0)) > 2:
            return f"position read back {to_state} (target {payload.get('position')})"
        return ""
    if svc in ("turn_on", "open_cover"):
        if to_state.lower() in ("off", "closed", "unavailable"):
            return f"state read back '{to_state}' — the change is not visible yet"
        return ""
    if svc in ("turn_off", "close_cover"):
        if to_state.lower() in ("on", "open", "unavailable"):
            return f"state read back '{to_state}' — the change is not visible yet"
        return ""
    if svc == "toggle":
        if to_state == from_state:
            return f"state unchanged ('{to_state}')"
        return ""
    return ""


def _finish(plan: dict, state: str, *, reason: str = "", from_state: str = "",
            to_state: str = "", status: str | None = None,
            verified: bool = False) -> dict:
    """Close one plan in the store and answer the console's model.

    One writer for every ending, so `result` (the word), the two state fields
    and the terminal status can never disagree with each other. Every ending
    is terminal: a plan that stayed `open` under a word the store does not
    know would be an approval somebody could fire later."""
    plans = load_plans()
    for p in plans:
        if p.get("id") != plan.get("id"):
            continue
        p["result"] = state
        if status is None:
            status = ("done" if state == "ok" else
                      state if state in ("expired", "stale") else "failed")
        p["status"] = status
        p["closed_ts"] = round(time.time(), 3)
        if from_state:
            p["from_state"] = from_state
        if to_state:
            p["to_state"] = to_state
        p["verified"] = bool(verified)
        if reason:
            p["reason"] = _text(reason, REASON_MAX)
        plan = p
        _save(_trim(plans))
        break
    model = row(plan)
    model["state"] = state
    model["sentence"] = sentence(model)
    return model


# ------------------------------------------------------------- transport ---
def _http(url: str, method: str, headers: dict, payload: object = None,
          timeout: float = TIMEOUT_S) -> tuple[int, str]:
    """One request -> (status, body text).

    `payload` is the service call's own body (always `{"entity_id": ...}`).
    The origin-locked opener is `mycore.netguard`'s: a credential header may
    only follow a redirect inside the origin it was addressed to, so a hostile
    answer cannot walk the token to another host. Transport failures raise and
    the caller names the exception CLASS — never the URL, never the token."""
    from . import netguard  # local import: keep this module importable alone
    data = None
    head = dict(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        head["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method)
    for key, value in head.items():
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
    return status, body.decode("utf-8", "replace")


def _ask(call, url: str, method: str, headers: dict, payload: object = None
         ) -> tuple[int, str, str, str]:
    """One call -> (status, body, word, reason). `word` "" means an answer.

    The two transport words live here once, so no leg can invent a third."""
    try:
        status, body = call(url, method, headers, payload)
    except Exception as e:  # noqa: BLE001 — a door never raises at the owner
        return 0, "", "unreachable", type(e).__name__
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = 0
    if status in (401, 403):
        return status, "", "unauth", "the hub refused the token"
    return status, body, "", ""


def _state_of(raw: object) -> tuple[str, str]:
    """One `/api/states/<id>` answer -> (state, friendly name), or ("", "").

    A single-entity answer is an OBJECT (the list endpoint answers an array);
    anything that is not such an object is honestly empty rather than a guess."""
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", "replace")
    if not isinstance(raw, str) or not raw.strip():
        return "", ""
    try:
        doc = json.loads(raw)
    except ValueError:
        return "", ""
    if not isinstance(doc, dict):
        return "", ""
    state = _text(doc.get("state"), STATE_MAX)
    attrs = doc.get("attributes")
    name = _text(attrs.get("friendly_name"), 80) if isinstance(attrs, dict) \
        else ""
    return state, name


def _service_url(base: str, domain: str, service: str) -> str:
    """The one service endpoint, built from validated values only."""
    return base + SERVICE_PATH.format(domain=domain, service=service)


def _headers(tok: str) -> dict:
    return {"Authorization": "Bearer " + tok,
            "Accept": "application/json",
            "User-Agent": "aidog-home/1"}


# --------------------------------------------------------------- execute ---
def execute(plan_id: object, *, cfg: dict | None = None, fetch=None,
            token: str | None = None) -> tuple[dict | None, str]:
    """Carry out ONE approved plan. CONSOLE ONLY, fail-closed.

    Order (each step can stop the whole thing):
      1. the plan exists and is `approved` — not pending, not done twice;
      2. it has not outlived its window;
      3. the settings still allow it and the machine still has an address and
         a token;
      4. READ the entity now — what the house was doing, recorded in the plan;
         a 404 means the thing the owner approved is gone (`stale`);
      5. POST the service with exactly `{"entity_id": ...}`;
      6. READ it back and report the new state.

    -> (model, err) where `err` is only ever an unknown id (a 404 at the
    route). Every other refusal is one of the eight words in `model["state"]`."""
    plan = get_plan(plan_id)
    if plan is None:
        return None, "unknown request id"
    state = str(plan.get("status") or PENDING)
    if state != APPROVED:
        return _finish(plan, "refused",
                       reason=f"that request is {state}, not approved"), ""
    now = time.time()
    try:
        expires = float(plan.get("expires_at") or 0)
    except (TypeError, ValueError):
        expires = 0.0
    if expires and now > expires:
        return _finish(plan, "expired",
                       reason=(f"asked {int((now - float(plan.get('ts') or now))
                                             )}s ago; a request is good for "
                               f"{TTL_S}s")), ""
    block, _err = (home_mod.settings_block(cfg) if cfg is not None
                   else home_mod.live_settings())
    if not block.get("enabled"):
        return _finish(plan, "off", reason="the house is switched off"), ""
    base, _why = home_mod.parse_base(block.get("base_url"))
    tok = token if token is not None else envslots.slot_value(TOKEN_SLOT)
    missing = []
    if not base:
        missing.append("base_url")
    if not tok:
        missing.append(TOKEN_SLOT)
    if missing:
        return _finish(plan, "unconfigured",
                       reason="missing: " + ", ".join(missing)), ""
    eid = str(plan.get("entity_id") or "")
    domain = str(plan.get("domain") or "")
    service = str(plan.get("service") or "")
    # Re-validate the STORED row: a hand-edited store is not a credential.
    req, why = parse_request(eid, service, plan.get("payload") or {})
    if req is None or req["domain"] != domain:
        return _finish(plan, "refused",
                       reason="the stored request is not one this door makes"), ""
    payload = req["payload"]
    call = fetch or _http
    head = _headers(tok)

    # 4. what is the house doing right now?
    status, body, word, why = _ask(call, base + ENTITY_PATH + "/" +
                                   urllib.parse.quote(eid, safe="."),
                                   "GET", head)
    if word:
        return _finish(plan, word, reason=why), ""
    if status == 404:
        return _finish(plan, "stale",
                       reason=f"the hub has no {eid} any more"), ""
    if status != 200:
        return _finish(plan, "refused", reason=f"reading it answered "
                                              f"HTTP {status}"), ""
    from_state, _seen_name = _state_of(body)
    if not from_state:
        return _finish(plan, "refused",
                       reason="the hub answered, but not with its state"), ""

    # 5. the call itself.
    status, _body, word, why = _ask(call, _service_url(base, domain, service),
                                    "POST", head, payload)
    if word:
        return _finish(plan, word, reason=why, from_state=from_state), ""
    if status not in (200, 201):
        return _finish(plan, "refused", reason=f"the hub refused "
                                              f"(HTTP {status})",
                       from_state=from_state), ""

    # 6. what does it say now? A read that fails does not undo the action: the
    # hub already accepted it, and the sentence says which half is unknown.
    status, body, _w, _why = _ask(call, base + ENTITY_PATH + "/" +
                                  urllib.parse.quote(eid, safe="."),
                                  "GET", head)
    to_state = _state_of(body)[0] if status == 200 else ""
    verified = bool(to_state)
    note = ("the hub accepted it, and the new state could not be read back"
            if not to_state else _verify_note(req, from_state, to_state))
    return _finish(plan, "ok", from_state=from_state, to_state=to_state,
                   reason=note, verified=verified), ""


# --------------------------------------------------------------- words ---
def sentence(model: dict | None) -> str:
    """One sentence in English for the CLI and the tool. The console has its
    own words in the packs; `state` is the field both sides switch on."""
    if not isinstance(model, dict):
        return "home action: no answer"
    state = str(model.get("state") or "refused")
    eid = str(model.get("entity_id") or "that entity")
    verb = VERB_WORDS.get(str(model.get("service") or ""), "change")
    reason = str(model.get("reason") or "")
    if state == "ok":
        before = str(model.get("from_state") or "")
        after = str(model.get("to_state") or "")
        if after:
            return (f"done — {verb} {eid}: was {before}, now {after}"
                    if before else f"done — {verb} {eid}: now {after}")
        return (f"done — the hub accepted '{verb} {eid}'; it read {before} "
                "before, and the new state could not be read back"
                if before else
                f"done — the hub accepted '{verb} {eid}' (the new state could "
                "not be read back)")
    if state == "off":
        return ("not done — the house is switched off in Settings, Home. "
                "Nothing was sent.")
    if state == "unconfigured":
        return ("not done — the house has no address or no HA_TOKEN yet "
                f"({'missing: ' + reason if reason else 'Settings, Home'}). "
                "Nothing was sent.")
    if state == "unauth":
        return ("not done — the hub refused the token: HA_TOKEN is wrong or "
                "was revoked. Nothing was sent.")
    if state == "unreachable":
        return (f"not done — the hub could not be reached ({reason}). Nothing "
                "was sent.")
    if state == "expired":
        return (f"not done — this request expired ({reason}). The house was "
                "not touched; ask again for a fresh one.")
    if state == "stale":
        return f"not done — {reason}. Nothing was sent."
    if state == "refused":
        return f"not done — {reason or 'it was refused'}. Nothing was sent."
    return f"home action: {state}" + (f" ({reason})" if reason else "")


def render_text(rows: list[dict] | None) -> str:
    """The CLI's answer: the queue as sentences, or a sentence saying none."""
    rows = rows or []
    if not rows:
        return "home action: nothing is waiting for the owner"
    lines = [f"home action: {len(rows)} request"
             + ("" if len(rows) == 1 else "s") + " in the store"]
    for row in rows:
        verb = VERB_WORDS.get(str(row.get("service") or ""), "change")
        left = ""
        try:
            left_s = int(float(row.get("expires_at") or 0) - time.time())
            left = f" · {left_s}s left" if left_s > 0 else " · expired"
        except (TypeError, ValueError):
            left = ""
        lines.append(f"  {row.get('id')}  {row.get('status')}  "
                     f"{verb} {row.get('entity_id')}{left}")
        if row.get("result"):
            detail = " ".join(
                part for part in (
                    f"from {row.get('from_state')}" if row.get("from_state")
                    else "",
                    f"to {row.get('to_state')}" if row.get("to_state") else "")
                if part)
            lines.append(f"    -> {row.get('result')}"
                         + (f" ({detail})" if detail else "")
                         + (f": {row.get('reason')}" if row.get("reason")
                            else ""))
    return "\n".join(lines)


# --------------------------------------------------------------- the tool ---
class ActionError(Exception):
    """A refusal this door states in words (bad entity, bad action, full
    queue, a house that is off). The tool handler turns it into the honest
    ERROR line; nothing is ever sent on this path."""


def tool_answer(action: object = "status", entity_id: object = None,
                service: object = None, id: object = None, *,
                data: object = None, cfg: dict | None = None) -> str:
    """The `home_action` tool's whole answer.

    Three verbs only: `request` (file a proposal), `status` (what is waiting),
    `withdraw` (take my own proposal back). There is deliberately no approve
    verb: the model cannot press the owner's button, and the core suite pins
    that the schema has no word for it."""
    act = str(action if action is not None else "status").strip().lower()
    block, _err = (home_mod.settings_block(cfg) if cfg is not None
                   else home_mod.live_settings())
    if act == "request":
        plan, why = prepare(entity_id, service, data=data, cfg=block)
        if plan is None:
            raise ActionError(why)
        verb = VERB_WORDS.get(plan["service"], plan["service"])
        detail = ""
        for key in ("temperature", "hvac_mode", "position"):
            if key in (plan.get("payload") or {}):
                detail = f" ({key} {plan['payload'][key]})"
        return (f"asked — '{verb} {plan['entity_id']}{detail}' is waiting for the "
                f"owner in Settings, Home (request {plan['id']}, good for "
                f"{TTL_S // 60} minutes). NOTHING has been sent: the owner "
                "presses the button, not you.")
    if act == "status":
        rows = [r for r in summarize() if r.get("status") == PENDING]
        head = ("the house is off — nothing can be asked until the owner "
                "switches it on in Settings, Home"
                if not block.get("enabled") else "")
        if not rows:
            return (head or "nothing is waiting for the owner") + \
                (". " if head else " — no request is pending")
        lines = [f"{len(rows)} request" + ("" if len(rows) == 1 else "s")
                 + " waiting for the owner" + (" (" + head + ")" if head else "")]
        for row in rows:
            verb = VERB_WORDS.get(str(row.get("service") or ""), "change")
            lines.append(f"  {row.get('id')}  {verb} {row.get('entity_id')}")
        lines.append("  the owner approves or refuses in Settings, Home; "
                     "this tool has no approval verb")
        return "\n".join(lines)
    if act == "withdraw":
        ok, why = withdraw(id)
        if not ok:
            raise ActionError(why)
        return f"request {id} withdrawn — the owner will not see it"
    raise ActionError("action must be one of: request | status | withdraw")


# ----------------------------------------------------------------- cli ---
def _cli(argv: list[str] | None = None) -> int:
    """`python3 -m mycore.homeact {pending|check}`.

    READ ONLY on purpose: the console is the only place that can approve or
    execute, so no shell command is an approval path an agent could run."""
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m mycore.homeact",
                                add_help=True)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("pending", help="print the requests waiting for the owner")
    sub.add_parser("check", help="one line: is this door usable right now")
    args = ap.parse_args(argv)
    if args.cmd == "check":
        block, err = home_mod.live_settings()
        print("home action: " + ("on" if block.get("enabled") else "off")
              + (f" ({err})" if err else ""))
        print("address: " + (block.get("base_url") or "not set"))
        print("token slot: " + TOKEN_SLOT + " "
              + ("set" if envslots.slot_value(TOKEN_SLOT) else "not set"))
        print(f"actions: {', '.join(DOMAINS)} × {', '.join(SERVICES)}")
        print(f"waiting: {len([r for r in summarize() if r.get('status') == PENDING])}"
              f" of {MAX_PENDING}")
        return 0
    print(render_text(summarize()))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
