"""The courier lane — one sealed envelope as a FILE (car F4, 2026-12-10).

Design: `docs/design/federation_design.md` D4 tier 3 and
`docs/features/federation.md` "The courier". The wire lane (`fedlink`) needs
both sides reachable at the same moment; the courier lane needs nothing but a
path the owner already trusts — a USB stick, an email attachment, a Telegram
DM. This module is the policy layer over `federation`'s envelope primitives:
it decides WHICH peer an envelope belongs to, refuses by WORD, and lands a
delivered message in that peer's thread as the same untrusted block the wire
lane writes.

What this module deliberately does NOT do:

  * no transport. It opens no socket and speaks no HTTP — the owner carries
    the file (the Telegram leg lives in `mycore/service.py`, which hands the
    bytes to the Bot API the same way every other file does).
  * no queue and no spool daemon: `save_for_peer` writes one file and
    `open_file` reads one file. There is no background retry, because a
    retry loop is the beginning of a broker.
  * no key handling of its own: sealing and opening go through
    `federation.seal_envelope` / `open_envelope`, and the pinned peer key
    through `federation.peer_public` (which re-checks the hash against the
    address on every read).
  * no echo. A refusal names one word and one field, never a text, a key or
    a path.

Both directions are fail-soft: a bad file, a missing identity, a peer that
was never pinned and an unwritable outbox each answer a word, and the caller
(the chat, the console card) wraps it in a sentence.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from . import fedlink
from . import federation

# The closed vocabulary the callers translate. Adding a word here means
# adding the pack key for it — the tests walk this tuple.
WORDS = (
    "no_identity",      # this install has no key yet
    "off",              # mycore.federation.enabled is false
    "courier_off",      # the owner picked "off" as his courier
    "courier_other",    # the owner picked the OTHER lane for this letter
    "unknown_peer",     # no peer row with that address
    "no_key",           # that peer was never pinned (dial once or re-pair)
    "empty_text",       # nothing to seal
    "too_long",         # past max_message_chars
    "seal",             # the AEAD refused (bounds, recipient)
    "write",            # the outbox is not writable
    "missing",          # the file is not there
    "unreadable",       # the file exists and cannot be read
    "shape",            # not a fed/1 document
    "wrong_to",         # sealed for a different address
    "stale",            # past its TTL
    "duplicate",        # this envelope id was already delivered
    "tamper",           # the AEAD did not open
    "oversized",        # past the size bound
    "store",            # the thread row could not be written
    "ok",               # delivered
)

SUFFIX = ".aidog"
OUTBOX_NAME = "outbox"


# ---------------------------------------------------------------- paths ----

def outbox_dir() -> Path:
    """Where `save_for_peer` drops a fresh envelope (bounded file count is
    the OWNER's business — this module never deletes his mail)."""
    return federation.state_dir() / OUTBOX_NAME


def outbox_name(addr: str, env_id: str) -> str:
    """`peer-<8>-<id>.aidog` — names the peer by prefix, kind by suffix, and
    is re-parsable: nothing here is a secret."""
    body = str(addr or "")[len(federation.ADDRESS_PREFIX):]
    return f"peer-{body[:8] or 'unknown'}-{str(env_id)[:16]}{SUFFIX}"


# ------------------------------------------------------- outbound (seal) ----

def save_for_peer(block: dict, addr: str, text: str, *,
                  path: str | Path | None = None,
                  now: float | None = None) -> dict:
    """Seal one message for ONE pinned peer and write it as an envelope file.

    -> {ok, reason, path, name, bytes, id, fp}. The caller (chat command or
    console) hands `path` to whatever channel the owner picked; this function
    itself never sends anything. `reason` is a word from `WORDS`.
    """
    def no(reason: str) -> dict:
        return {"ok": False, "reason": reason, "path": "", "name": "",
                "bytes": 0, "id": "", "fp": ""}

    if not block.get("enabled"):
        return no("off")
    identity = federation.load_identity()
    if identity is None:
        return no("no_identity")
    row = federation.peer_row(block, str(addr or ""))
    if row is None:
        return no("unknown_peer")
    public = federation.peer_public(block, str(addr or ""))
    if public is None:
        # Sealing needs the peer's PUBLIC half, and this install only has it
        # when it was pasted in at pairing time. Saying so is the honest
        # answer: a courier letter cannot be written without the address's
        # own key, and guessing is how you mail a stranger.
        return no("no_key")
    clean = str(text or "").strip()
    if not clean:
        return no("empty_text")
    limit = int(block.get("max_message_chars") or federation.TEXT_MAX_CHARS)
    if len(clean) > limit:
        return no("too_long")
    try:
        envelope = federation.seal_envelope(
            identity, public, str(addr), clean, now=now, max_chars=limit)
    except (federation.FedError, ValueError, TypeError):
        return no("seal")
    target = Path(path) if path is not None else (
        outbox_dir() / outbox_name(str(addr), str(envelope.get("id") or "")))
    try:
        written = federation.save_envelope(target, envelope)
        nbytes = written.stat().st_size
    except (federation.FedError, OSError):
        return no("write")
    fedlink.audit_append(federation.state_dir(),
                         federation.audit_line("out", str(addr), "text",
                                               nbytes, "courier"))
    from . import fedcrypto
    return {"ok": True, "reason": "ok", "path": str(written),
            "name": written.name, "bytes": nbytes,
            "id": str(envelope.get("id") or ""),
            "fp": fedcrypto.fingerprint(public)}


# -------------------------------------------------------- inbound (open) ----

def open_file(block: dict, path: str | Path, *,
              now: float | None = None) -> dict:
    """Open one envelope FILE (the file leg / a forwarded document)."""
    target = Path(path)
    if not target.exists():
        return {"ok": False, "reason": "missing", "addr": "", "name": "",
                "id": "", "text": ""}
    try:
        raw = target.read_bytes()
    except OSError:
        return {"ok": False, "reason": "unreadable", "addr": "", "name": "",
                "id": "", "text": ""}
    return open_raw(block, raw, now=now)


def open_raw(block: dict, raw: bytes, *, now: float | None = None) -> dict:
    """Open envelope BYTES and deliver them into the sender's thread.

    -> {ok, reason, addr, name, id, text}. The text is RETURNED to the caller
    (the chat prints a one-line receipt) and is already stored as the
    untrusted block, exactly like a wire delivery.
    """
    def no(reason: str, addr: str = "") -> dict:
        return {"ok": False, "reason": reason, "addr": addr, "name": "",
                "id": "", "text": ""}

    if not block.get("enabled"):
        return no("off")
    identity = federation.load_identity()
    if identity is None:
        return no("no_identity")
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return no("shape")
    if len(raw) > federation.ENVELOPE_MAX_BYTES + 1024:
        return no("oversized")
    try:
        envelope = federation.decode_envelope(bytes(raw))
    except federation.FedError:
        return no("shape")
    sender = str(envelope.get("from") or "")
    row = federation.peer_row(block, sender)
    if row is None:
        return no("unknown_peer", sender)
    public = federation.peer_public(block, sender)
    if public is None:
        return no("no_key", sender)
    seen = federation.load_seen()
    result = federation.open_envelope(
        identity, envelope, public, now=now, seen=seen,
        max_chars=int(block.get("max_message_chars")
                      or federation.TEXT_MAX_CHARS))
    if not result.get("ok"):
        word = str(result.get("reason") or "shape")
        _audit("in", sender, str(envelope.get("kind") or ""), len(raw), word)
        return no(word, sender)
    if str(result.get("from") or "") != sender:
        _audit("in", sender, str(envelope.get("kind") or ""), len(raw),
               "wrong_from")
        return no("shape", sender)
    federation.remember(result["id"])
    name = str(row.get("name") or "")
    try:
        fedlink.thread_append(federation.state_dir(), sender, name,
                              result["text"])
    except (OSError, federation.FedError):
        _audit("in", sender, str(result.get("kind") or ""), len(raw), "store")
        return no("store", sender)
    _audit("in", sender, str(result.get("kind") or ""), len(raw), "courier")
    return {"ok": True, "reason": "ok", "addr": sender, "name": name,
            "id": str(result.get("id") or ""), "text": result["text"]}


def _audit(direction: str, addr: str, kind: str, nbytes: int,
           outcome: str) -> None:
    fedlink.audit_append(federation.state_dir(),
                         federation.audit_line(direction, addr, kind, nbytes,
                                               outcome))


# ------------------------------------------------------------- chat gate ----

def courier_leg(block: dict) -> str:
    """-> "off" | "telegram" | "file" | "email": what the owner picked.

    The Telegram legs refuse when this is `off` (an owner who turned the
    courier off expects his chat to stay quiet) and answer a distinct word
    when it is a leg this build cannot carry (`email` today)."""
    return str(block.get("courier") or "off")


def telegram_allowed(block: dict) -> str:
    """-> "" when the chat legs may run, else the refusal word."""
    leg = courier_leg(block)
    if leg == "telegram":
        return ""
    if leg == "off":
        return "courier_off"
    return "courier_other"                      # file (or email) picked


def file_allowed(block: dict) -> str:
    """-> "" when the file legs may run, else the refusal word."""
    leg = courier_leg(block)
    if leg == "file":
        return ""
    if leg == "off":
        return "courier_off"
    return "courier_other"                      # telegram (or email) picked
