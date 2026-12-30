"""mycore.broker — the second signature (car V-2).

Source of the requirement: the prior art survey's V-2 row (owner-only vault,
`docs/research/violoop_competitive_survey.md` — not shipped), whose strongest
claim was that its approval button did not hang off the agent's own computer:
a separate chip held the key, so the agent could ASK and never DECIDE.

Software cannot buy that chip. What it can do is remove the decision from
every surface the agent can reach, and that is what this module is:

    a request   is something the agent (or the console) may create: "this
                plan, exactly this digest, wants to move money".
    a decision  is made by a human in a terminal: `aidog broker approve <id>`
                prints what it is about and asks for a y/N. There is NO tool
                wrapper around `decide()` and NO HTTP route that reaches it —
                the agent's own surfaces structurally cannot approve.
    a signature is one row in a tamper-evident ledger: HMAC over the record,
                single use, bound to the request's digest, expiring on its
                own clock. A hand-edited row verifies as invalid and is never
                honoured, so "the record says approved" is not the same as
                "an approval happened".

Honest limit (stated in the docs and in the console's own copy): this stops
the model, a bug, a replay and a confused click. It does not stop a process
that already runs as the owner and reads the owner's files — that needs
hardware, which is exactly why the prior art ships a button.

Contracts (asserted by the `broker:` lane in `mycore/tests/run.py`):

* PURE POLICY. Every decision function takes a decoded document plus `now`;
  nothing here reads the clock, the network or the locale on its own.
* BOUNDED. `MAX_ROWS` records, at most `max_pending` live requests, TTL on
  every request, 0600 file / 0700 directory, atomic replace.
* NO PATH FROM THE AGENT. `decide()` requires `by_human=True` from its caller
  (the CLI proves a terminal, the chat proves an allowlisted sender) and is
  not wrapped by any tool or route.
* TAMPER-EVIDENT. Every row carries its own HMAC; a row whose signature does
  not verify is counted as invalid and can neither be decided nor consumed.

English-only source (repo i18n policy); the words a person reads live in the
locale packs under `broker.*`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile state seam)

BROKER_FILE = "broker_ledger.json"
KEY_FILE = "broker.key"
STATE_VERSION = 1

# The requests this build can gate. A kind is a FAMILY of decision, not a
# tool name: the console asks for one, the plan store owns the payload.
KINDS: tuple[str, ...] = ("exchange-plan", "fleet-plan", "wallet-policy",
                          "desktop-action")
MONEY_KINDS: tuple[str, ...] = ("exchange-plan", "fleet-plan")

DEFAULTS: dict = {
    "enabled": True,      # a money approval should need a human out of the box
    "gate": "money",      # off | money | all
    "ttl_sec": 900,       # a request nobody signs dies in 15 minutes
    "max_pending": 16,    # how many live requests may wait at once
}
SETTINGS_KEYS: tuple[str, ...] = tuple(DEFAULTS)
GATES: tuple[str, ...] = ("off", "money", "all")
TTL_MIN, TTL_MAX = 60, 7200
PENDING_MIN, PENDING_MAX = 1, 64

MAX_ROWS = 64                    # records kept (oldest decided row is pruned)
SUMMARY_MAX_CHARS = 120
REF_MAX_CHARS = 64
ROW_STATUSES: tuple[str, ...] = ("pending", "approved", "rejected",
                                 "consumed")
# SSOT E-AUTH-1: assurance ladder. L4/L5 always require a key QR proof;
# click/totp can never satisfy them. L0/L1 are automatic and never reach the
# broker; L2 defaults to click; L3 requires TOTP (verified by the caller
# before decide_totp / decide with proof).
ASSURANCES: tuple[str, ...] = ("click", "totp", "keyqr")
ASSURANCE_RANK = {"click": 0, "totp": 1, "keyqr": 2}
RISK_LEVELS: tuple[str, ...] = ("L0", "L1", "L2", "L3", "L4", "L5")
POLICY: dict[str, str] = {
    "L0": "click", "L1": "click", "L2": "click", "L3": "totp",
    "L4": "keyqr", "L5": "keyqr",
}
ID_RE = re.compile(r"^br_[0-9a-f]{12}$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
REF_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
SIG_LEN = 32                     # hex chars kept from the HMAC


class BrokerError(Exception):
    """A refusal a caller must show verbatim (never a traceback)."""


# ---------------------------------------------------------------- settings --
def settings_block(raw: object) -> tuple[dict, str]:
    """The stored `broker` block, validated. (block, error) — the console's
    patch validator and the tool share this one grammar."""
    if raw is None:
        return dict(DEFAULTS), ""
    if not isinstance(raw, dict):
        return dict(DEFAULTS), "broker must be an object"
    out = dict(DEFAULTS)
    for key, val in raw.items():
        if key not in DEFAULTS:
            return out, f"unknown broker key: {key}"
        if key == "enabled":
            if not isinstance(val, bool):
                return out, "broker.enabled must be true|false"
            out[key] = val
        elif key == "gate":
            if val not in GATES:
                return out, f"broker.gate must be {'|'.join(GATES)}"
            out[key] = val
        elif key == "ttl_sec":
            if not isinstance(val, int) or isinstance(val, bool) \
                    or not TTL_MIN <= val <= TTL_MAX:
                return out, f"broker.ttl_sec must be an integer of {TTL_MIN}..{TTL_MAX}"
            out[key] = val
        elif key == "max_pending":
            if not isinstance(val, int) or isinstance(val, bool) \
                    or not PENDING_MIN <= val <= PENDING_MAX:
                return out, ("broker.max_pending must be an integer of "
                             f"{PENDING_MIN}..{PENDING_MAX}")
            out[key] = val
    return out, ""


def live_settings(repo: Path | None = None) -> tuple[dict, str]:
    """The effective block for THIS machine. Never raises: a corrupt settings
    file reads as the defaults with the error carried alongside."""
    try:
        stored = json.loads(pp.settings_path(repo or REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(DEFAULTS), ""
    block = stored.get("broker") if isinstance(stored, dict) else None
    return settings_block(block)


def gate_applies(kind: str, block: dict | None = None) -> bool:
    """Does this family need the second signature on THIS machine?"""
    cfg = dict(DEFAULTS) if block is None else block
    if not cfg.get("enabled"):
        return False
    gate = cfg.get("gate") or "money"
    if gate == "off":
        return False
    if gate == "all":
        return kind in KINDS
    return kind in MONEY_KINDS


# ------------------------------------------------------------------ digest --
def digest_of(fields: dict) -> str:
    """The digest a request is bound to: sha256 of the canonical JSON.

    Approving one digest can never approve another, so "approve this $10
    order" cannot become "$10,000" between the question and the signature."""
    try:
        raw = json.dumps(fields, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode("ascii")
    except (TypeError, ValueError):
        raise BrokerError("a request digest needs plain JSON values")
    return hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------ storage --
def state_root(state_dir: str | Path | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir)
    return pp.state_dir(REPO)


def store_path(state_dir: str | Path | None = None) -> Path:
    return state_root(state_dir) / BROKER_FILE


def key_path(state_dir: str | Path | None = None) -> Path:
    return state_root(state_dir) / KEY_FILE


def _ensure_private(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
    except OSError:
        pass


def _key(state_dir: str | Path | None = None, *, create: bool = True) -> bytes:
    """The signing key. Created on first use, 0600, never returned to a caller
    that prints. False-y bytes when absent and not creating."""
    path = key_path(state_dir)
    try:
        raw = path.read_bytes().strip()
        if len(raw) >= 32:
            return raw
    except OSError:
        pass
    if not create:
        return b""
    _ensure_private(path)
    material = secrets.token_hex(32).encode("ascii")
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, material)
    finally:
        os.close(fd)
    return material


def _sign(row: dict, key: bytes) -> str:
    body = {k: v for k, v in row.items() if k != "sig"}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=True).encode("ascii")
    return hmac.new(key, raw, hashlib.sha256).hexdigest()[:SIG_LEN]


def _signed(row: dict, key: bytes) -> dict:
    row = {k: v for k, v in row.items() if k != "sig"}
    row["sig"] = _sign(row, key)
    return row


def empty() -> dict:
    return {"version": STATE_VERSION, "rows": []}


def load(state_dir: str | Path | None = None) -> dict:
    """Read the ledger. Anything unreadable is an EMPTY ledger, never a
    traceback: a broken file must not invent approvals OR block the product."""
    path = store_path(state_dir)
    _ensure_private(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty()
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return empty()
    return {"version": STATE_VERSION, "rows": [r for r in rows if isinstance(r, dict)]}


def save(doc: dict, state_dir: str | Path | None = None) -> bool:
    path = store_path(state_dir)
    rows = [r for r in (doc.get("rows") or []) if isinstance(r, dict)][:MAX_ROWS]
    body = json.dumps({"version": STATE_VERSION, "rows": rows},
                      ensure_ascii=True, separators=(",", ":"))
    try:
        _ensure_private(path)
        tmp = path.with_suffix(path.suffix + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, body.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ records --
def _num(value: object, lo: float = 0.0) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if val != val or val < lo:
        return None
    return val


def _str(value: object, cap: int) -> str:
    text = " ".join(str(value or "").split())[:cap]
    return text


def _expired(row: dict, now: float) -> bool:
    exp = _num(row.get("expires"))
    return exp is not None and exp <= now


def _status(row: dict, now: float) -> str:
    """The status a reader should believe: an expired pending request is
    expired, whatever the row says."""
    status = str(row.get("status") or "")
    if status not in ROW_STATUSES:
        return "invalid"
    if status == "pending" and _expired(row, now):
        return "expired"
    return status


def _find(doc: dict, request_id: str) -> dict | None:
    for row in doc.get("rows") or []:
        if isinstance(row, dict) and row.get("id") == request_id:
            return row
    return None


def _prune(rows: list[dict]) -> list[dict]:
    if len(rows) <= MAX_ROWS:
        return rows
    return rows[:MAX_ROWS]


def required_assurance(level: object = "L2") -> str:
    """Policy matrix lookup: an unknown level fails closed to keyqr."""
    if isinstance(level, str) and level in POLICY:
        return POLICY[level]
    return "keyqr"


def request(kind: object, ref: object, digest: object, summary: object, *,
            state_dir: str | Path | None = None, now: float | None = None,
            block: dict | None = None, max_pending: int | None = None,
            level: str = "L2") -> dict:
    """Open (or re-open) a request for a human's signature.

    Idempotent by (kind, ref, digest): asking twice returns the row already
    waiting — a model that retries a call must not fill the queue with copies.
    Raises BrokerError with the reason a person should read."""
    if kind not in KINDS:
        raise BrokerError(f"unknown request kind: {kind}")
    ref_s = _str(ref, REF_MAX_CHARS)
    if not REF_RE.match(ref_s):
        raise BrokerError("a request needs a plan id (letters, digits, _ . : -)")
    if not isinstance(digest, str) or not DIGEST_RE.match(digest):
        raise BrokerError("a request needs the plan's digest (64 hex chars)")
    summary_s = _str(summary, SUMMARY_MAX_CHARS) or ref_s
    if not isinstance(level, str) or level not in RISK_LEVELS:
        raise BrokerError("risk level must be L0..L5")
    need = required_assurance(level)
    cfg = dict(DEFAULTS) if block is None else block
    stamp = float(now if now is not None else time.time())
    cap = int(max_pending if max_pending is not None else cfg.get("max_pending")
              or DEFAULTS["max_pending"])
    ttl = int(cfg.get("ttl_sec") or DEFAULTS["ttl_sec"])
    doc = load(state_dir)
    key = _key(state_dir)
    for row in doc["rows"]:
        if (_status(row, stamp) == "pending" and row.get("kind") == kind
                and row.get("ref") == ref_s and row.get("digest") == digest):
            return dict(row, reused=True)
    live = [r for r in doc["rows"] if _status(r, stamp) == "pending"]
    if len(live) >= cap:
        raise BrokerError(
            f"{cap} requests are already waiting for a signature — sign or "
            "reject those first (aidog broker list)")
    row = {"id": "br_" + secrets.token_hex(6), "kind": kind, "ref": ref_s,
           "digest": digest, "summary": summary_s, "created": stamp,
           "expires": stamp + ttl, "status": "pending", "decided": None,
           "at": None, "level": level, "required_assurance": need,
           "assurance": None, "credential_id": None,
           "action_digest": digest}
    doc["rows"] = _prune([dict(row, sig=_sign(row, key))] + doc["rows"])
    if not save(doc, state_dir):
        raise BrokerError("could not write the approval ledger")
    return doc["rows"][0]


def pending(*, state_dir: str | Path | None = None,
            now: float | None = None) -> list[dict]:
    stamp = float(now if now is not None else time.time())
    rows = [r for r in load(state_dir)["rows"] if _status(r, stamp) == "pending"]
    rows.sort(key=lambda r: _num(r.get("created")) or 0.0, reverse=True)
    return [public_row(r, stamp) for r in rows]


def waiting_row(request_id: str, *, state_dir: str | Path | None = None,
                now: float | None = None) -> dict | None:
    """The INTERNAL row for one live request, for in-process callers that must
    know its full digest (the chat path applies the plan it just signed).

    `pending()` deliberately hands out a digest PREFIX — a page renders it,
    it does not spend it. This one verifies the signature before returning,
    so an altered record can never be applied."""
    stamp = float(now if now is not None else time.time())
    key = _key(state_dir, create=False)
    if not key:
        return None
    row = _find(load(state_dir), str(request_id or "").strip())
    if row is None or _status(row, stamp) != "pending":
        return None
    if row.get("sig") != _sign(row, key):
        return None
    return dict(row)


def public_row(row: dict, now: float | None = None) -> dict:
    """What a reader may see: the ask, its digest prefix, its age. Never the
    signature, never free text beyond the summary the requester wrote."""
    stamp = float(now if now is not None else time.time())
    created = _num(row.get("created")) or 0.0
    digest = str(row.get("digest") or "")
    return {"id": str(row.get("id") or ""),
            "kind": str(row.get("kind") or ""),
            "ref": str(row.get("ref") or ""),
            "digest": digest[:12],
            "summary": str(row.get("summary") or "")[:SUMMARY_MAX_CHARS],
            "status": _status(row, stamp),
            "age_sec": int(max(0.0, stamp - created)) if created else None,
            "expires_in_sec": (int(_num(row.get("expires")) - stamp)
                               if _num(row.get("expires")) else None),
            "level": str(row.get("level") or "L2"),
            "required_assurance": str(row.get("required_assurance") or "click"),
            "assurance": row.get("assurance"),
            "credential_id": row.get("credential_id"),
            "action_digest": digest[:12],
            "command": command_for(str(row.get("id") or ""))}


def command_for(request_id: str) -> str:
    return f"aidog broker approve {request_id}"


def _assurance_ok(required: str, got: str | None) -> bool:
    return ASSURANCE_RANK.get(str(got or ""), -1) >= ASSURANCE_RANK.get(str(required or "click"), 99)


def decide(request_id: str, action: str, *,
           state_dir: str | Path | None = None, now: float | None = None,
           by_human: bool = False, assurance: str = "click",
           credential_id: str | None = None, proof: dict | None = None) -> dict:
    """Sign (or refuse) ONE request on a human's word.

    `by_human` is the caller's promise that a person asked for this, and it
    is the only thing standing between an agent and its own approval — so
    only two callers in the product pass True:

    * `deploy/aidog_persist.py` (CLI), which has proved `sys.stdin.isatty()`
      and read a y/N from that terminal;
    * `mycore/service.py` (`/approve <id>` in chat), which runs ONLY for a
      message from an allowlisted chat — an update the model cannot produce
      because Telegram delivers it, not the model.

    No HTTP handler and no tool passes True, and there is no path that
    decides without one."""
    if not by_human:
        raise BrokerError("a decision needs a human at a terminal")
    if action not in ("approve", "reject"):
        raise BrokerError("action must be approve|reject")
    rid = str(request_id or "").strip()
    if not ID_RE.match(rid):
        raise BrokerError("that is not a request id (br_ + 12 hex chars)")
    stamp = float(now if now is not None else time.time())
    doc = load(state_dir)
    key = _key(state_dir)
    row = _find(doc, rid)
    if row is None:
        raise BrokerError(f"unknown request {rid}")
    if row.get("sig") != _sign(row, key):
        raise BrokerError("this record was altered after it was written — "
                          "nothing was decided (aidog broker list)")
    status = _status(row, stamp)
    if status == "expired":
        raise BrokerError("this request has expired — ask again")
    if status != "pending":
        raise BrokerError(f"this request is already {status}")
    if action == "approve":
        need = str(row.get("required_assurance") or "click")
        if assurance == "keyqr":
            raise BrokerError("use the phone QR approval ceremony for keyqr")
        if assurance == "totp" and not (isinstance(proof, dict)
                                        and proof.get("totp_verified") is True):
            raise BrokerError("this request needs a verified phone code")
        if not _assurance_ok(need, assurance):
            raise BrokerError(f"this request needs a {need} approval")
    else:
        if assurance not in ASSURANCES:
            raise BrokerError("assurance must be click|totp|keyqr")
    decided = dict(row, status=("approved" if action == "approve" else "rejected"),
                   decided=stamp, at="terminal",
                   assurance=(assurance if action == "approve" else "click"),
                   credential_id=(credential_id if action == "approve" else None))
    doc["rows"] = _prune([_signed(decided, key)
                          if r is row else r for r in doc["rows"]])
    if not save(doc, state_dir):
        raise BrokerError("could not write the approval ledger")
    return public_row(decided, stamp)


def decide_keyqr(request_id: str, *, proof: object,
                 state_dir: str | Path | None = None, now: float | None = None) -> dict:
    """Approve ONE request only with a verified CKX-K response proof.

    The proof comes from the phone QR ceremony after the local authority
    verified signature/challenge/tx/credential/expiry. This function still
    refuses any attempt to use it for a different request or digest, and a
    click/TOTP path can never call its way here (decide(keyqr) refuses)."""
    rid = str(request_id or "").strip()
    if not ID_RE.match(rid):
        raise BrokerError("that is not a request id (br_ + 12 hex chars)")
    if not isinstance(proof, dict) or proof.get("verified") is not True:
        raise BrokerError("a key QR approval needs a verified phone response")
    stamp = float(now if now is not None else time.time())
    doc = load(state_dir)
    key = _key(state_dir)
    row = _find(doc, rid)
    if row is None:
        raise BrokerError(f"unknown request {rid}")
    if row.get("sig") != _sign(row, key):
        raise BrokerError("this record was altered after it was written — "
                          "nothing was decided (aidog broker list)")
    status = _status(row, stamp)
    if status == "expired":
        raise BrokerError("this request has expired — ask again")
    if status != "pending":
        raise BrokerError(f"this request is already {status}")
    if str(proof.get("approval_id") or "") != rid:
        raise BrokerError("this phone approval belongs to another request")
    tx = proof.get("tx")
    if not isinstance(tx, dict) or str(tx.get("nonce") or "") != rid:
        raise BrokerError("the phone approval is not bound to this request")
    digest = str(row.get("digest") or "")
    resource = str(tx.get("resource") or "")
    if not digest or digest not in resource:
        raise BrokerError("the phone approval is not bound to this action digest")
    cred_id = str(proof.get("credential_id") or "")
    if not cred_id:
        raise BrokerError("the phone approval carries no credential")
    decided = dict(row, status="approved", decided=stamp, at="keyqr",
                   assurance="keyqr", credential_id=cred_id)
    doc["rows"] = _prune([_signed(decided, key)
                          if r is row else r for r in doc["rows"]])
    if not save(doc, state_dir):
        raise BrokerError("could not write the approval ledger")
    return public_row(decided, stamp)


def decide_totp(request_id: str, *, code: str, verify_fn,
                state_dir: str | Path | None = None, now: float | None = None) -> dict:
    """Approve a TOTP-level request after a fresh code verification.

    `verify_fn(code)` is the product's local TOTP verifier (rate limited,
    replay-safe); this helper only binds a successful verification to THIS
    pending row and refuses click-only paths from satisfying it."""
    rid = str(request_id or "").strip()
    if not ID_RE.match(rid):
        raise BrokerError("that is not a request id (br_ + 12 hex chars)")
    stamp = float(now if now is not None else time.time())
    doc = load(state_dir)
    key = _key(state_dir)
    row = _find(doc, rid)
    if row is None:
        raise BrokerError(f"unknown request {rid}")
    if row.get("sig") != _sign(row, key):
        raise BrokerError("this record was altered after it was written — "
                          "nothing was decided (aidog broker list)")
    if _status(row, stamp) == "expired":
        raise BrokerError("this request has expired — ask again")
    if _status(row, stamp) != "pending":
        raise BrokerError(f"this request is already {_status(row, stamp)}")
    need = str(row.get("required_assurance") or "click")
    if need not in ("click", "totp"):
        raise BrokerError("this request needs a key QR approval")
    try:
        ok = bool(verify_fn(code))
    except Exception:  # noqa: BLE001 — verifier refusal is a refusal
        ok = False
    if not ok:
        raise BrokerError("that phone code was not accepted")
    decided = dict(row, status="approved", decided=stamp, at="totp",
                   assurance="totp", credential_id="totp")
    doc["rows"] = _prune([_signed(decided, key)
                          if r is row else r for r in doc["rows"]])
    if not save(doc, state_dir):
        raise BrokerError("could not write the approval ledger")
    return public_row(decided, stamp)


def peek(kind: str, ref: str, digest: str, *,
         state_dir: str | Path | None = None,
         now: float | None = None) -> dict | None:
    """The signature waiting for this exact ask, if there is one (no write)."""
    stamp = float(now if now is not None else time.time())
    key = _key(state_dir, create=False)
    if not key:
        return None
    for row in load(state_dir)["rows"]:
        if (_status(row, stamp) != "approved" or row.get("kind") != kind
                or row.get("ref") != ref or row.get("digest") != digest):
            continue
        if row.get("sig") != _sign(row, key):
            continue
        return public_row(row, stamp)
    return None


def consume(kind: str, ref: str, digest: str, *,
            state_dir: str | Path | None = None,
            now: float | None = None) -> dict:
    """Take the signature waiting for this exact ask, once.

    A signature is consumed by the decision it authorizes, so a replay of the
    same request (or the same plan approved twice) finds nothing. Raises
    BrokerError naming what is missing."""
    stamp = float(now if now is not None else time.time())
    key = _key(state_dir)
    doc = load(state_dir)
    live: dict | None = None
    for row in doc["rows"]:
        if (_status(row, stamp) == "approved" and row.get("kind") == kind
                and row.get("ref") == ref and row.get("digest") == digest
                and row.get("sig") == _sign(row, key)):
            live = row
            break
    if live is None:
        raise BrokerError("no signature for this exact request yet")
    if not _assurance_ok(str(live.get("required_assurance") or "click"),
                         str(live.get("assurance") or "click")):
        raise BrokerError("this approval does not carry the required assurance")
    spent = _signed(dict(live, status="consumed", decided=stamp), key)
    doc["rows"] = _prune([spent if r is live else r for r in doc["rows"]])
    if not save(doc, state_dir):
        raise BrokerError("could not write the approval ledger")
    return public_row(spent, stamp)


# ---------------------------------------------------------------- read faces --
def verify(*, state_dir: str | Path | None = None,
           now: float | None = None) -> dict:
    """How many records still match their own signature (doctor + console)."""
    stamp = float(now if now is not None else time.time())
    key = _key(state_dir, create=False)
    counts = {"rows": 0, "valid": 0, "invalid": 0, "pending": 0,
              "approved": 0, "consumed": 0}
    for row in load(state_dir)["rows"]:
        counts["rows"] += 1
        if key and row.get("sig") == _sign(row, key):
            counts["valid"] += 1
        else:
            counts["invalid"] += 1
            continue
        status = _status(row, stamp)
        if status == "pending":
            counts["pending"] += 1
        elif status == "approved":
            counts["approved"] += 1
        elif status == "consumed":
            counts["consumed"] += 1
    return counts


def summary(*, state_dir: str | Path | None = None,
            block: dict | None = None, now: float | None = None) -> dict:
    """The console's read model: is the broker armed here, what is waiting,
    and what the operator should type. Counts and ids only — never a key, a
    signature or a path."""
    cfg = dict(DEFAULTS) if block is None else block
    stamp = float(now if now is not None else time.time())
    counts = verify(state_dir=state_dir, now=stamp)
    try:
        rows = [r for r in pending(state_dir=state_dir, now=stamp)
                if gate_applies(str(r.get("kind") or ""), cfg)]
    except OSError:
        rows = []
    return {"enabled": bool(cfg.get("enabled")), "gate": str(cfg.get("gate")),
            "ttl_sec": int(cfg.get("ttl_sec") or DEFAULTS["ttl_sec"]),
            "counts": counts, "pending": rows[:8],
            "waiting": len(rows)}


def ckxk_revoked(cred_id: str, *, state_dir: str | Path | None = None,
                 now: float | None = None) -> int:
    """Invalidate unconsumed keyqr approvals tied to a revoked credential."""
    cid = str(cred_id or "")
    if not cid:
        return 0
    stamp = float(now if now is not None else time.time())
    doc = load(state_dir)
    key = _key(state_dir, create=False)
    if not key:
        return 0
    rows = []
    changed = 0
    for row in doc.get("rows", []):
        if (row.get("credential_id") == cid and row.get("assurance") == "keyqr"
                and _status(row, stamp) in ("approved", "pending")):
            rows.append(_signed(dict(row, status="rejected", decided=stamp,
                                     at="revoked"), key))
            changed += 1
        else:
            rows.append(row)
    if changed:
        doc["rows"] = rows
        save(doc, state_dir)
    return changed
