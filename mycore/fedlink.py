"""mycore.fedlink — F2b(2): the TCP transport under the XX handshake.

Design authority: docs/design/federation_design.md (D2, D4, §5, §6). Phase
F2 is split in two on purpose: `mycore.noise` (F2a) proves the protocol with
no socket in sight, and THIS module is the only place in the tree that opens
one. What it adds is wiring, not cryptography:

  * `Listener` — one TCP port, bound ONLY when `mycore.federation.enabled`
    is true AND at least one peer exists. `enabled: false` reaches no wire at
    all (the F1 test still asserts the module boundary; this module is the
    named exception and it is dark by default).
  * One connection = one `noise.HandshakeState`. A connection carries at
    most `MAX_FRAMES` messages; each message is the SAME `fed/1` envelope a
    courier would carry, inside a length-prefixed AEAD frame, so the wire and
    a `.aidog` file agree on what a message is. The transport nonce never
    spans connections.
  * The responder's allow-list check IS the handshake: after XX the peer's
    static key is known, `address_of()` turns it into an address, and an
    address that is not in `peers` is dropped silently — no bounce that would
    confirm this port answers. The per-peer `RateBucket`, the TTL and the
    duplicate-id store come from F1/F2b(1) unchanged.
  * A delivered message lands in `<state>/federation/peer-<addr8>.jsonl`
    through `mycore.session`, wrapped by `federation.peer_block()` — the
    text is an `untrusted` quotation and nothing else. Nothing here calls a
    model, a tool or the leash; the agent only ever sees the block through
    the system stack's one rule (`federation.peer_rule`).
  * One audit line per connection and per envelope (direction, 8-char
    address prefix, kind, bytes, outcome) in `<state>/federation/audit.jsonl`.
    Never text, never a key, never a full address.

Honest limits (stated in the capability doc as well): hand-written crypto,
not audited; no padding and no length hiding, so an observer sees sizes and
timing; the allow-list IS the spam defense; and a listener is a listening
port — the owner opens one deliberately (loopback by default) and the
product never relays for anybody.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402

from . import federation, noise, session

CONNECT_TIMEOUT = 10.0          # dial: TCP connect
IO_TIMEOUT = 10.0               # every subsequent read/write on a connection
MAX_FRAMES = 32                 # messages per connection (one hang cannot drain us)
MAX_CONNECTIONS = 8             # concurrent handler threads
FLIGHT1_BYTES = 32              # `-> e`
FLIGHT2_BYTES = 32 + 48         # `<- e, ee, s, es`
FLIGHT3_BYTES = 48              # `-> s, se`  (encrypted static + tag)
AUDIT_NAME = "audit.jsonl"
AUDIT_MAX_BYTES = 256 * 1024
AUDIT_KEEP = 500
HOST_CHARS = set("abcdefghijklmnopqrstuvwxyz"
                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


class LinkError(Exception):
    """Transport-level failure (a closed connection, a short flight, a bad
    frame). The message names the STEP, never a key and never text."""


# ------------------------------------------------------------ addresses ----

def thread_path(directory: str | Path, addr: str) -> Path:
    """`peer-<first 8 chars of the address body>.jsonl` — a file name that
    cannot leak a key, and is stable for the life of the pairing."""
    body = str(addr or "")[len(federation.ADDRESS_PREFIX):]
    if len(body) < 8:
        raise federation.FedError("thread needs an aidog: address")
    return Path(directory) / f"peer-{body[:8]}.jsonl"


def thread_read(directory: str | Path, addr: str, limit: int = 50) -> list[dict]:
    """Newest-last rows for the console's read-only mirror. Content is the
    untrusted block exactly as it was delivered."""
    try:
        path = thread_path(directory, addr)
    except federation.FedError:
        return []
    if not path.is_file():
        return []
    rows = session.Session(path).load()
    keep = max(1, min(int(limit or 50), 200))
    return [{"role": str(r.get("role") or ""),
             "content": str(r.get("content") or ""),
             "ts": r.get("ts")} for r in rows[-keep:]]


THREAD_PREVIEW = 20


THREAD_VIEW_ROWS = 10
THREAD_VIEW_CHARS = 2000


def thread_view(directory: str | Path, addr: str, *,
                limit: int = THREAD_VIEW_ROWS,
                max_chars: int = THREAD_VIEW_CHARS) -> list[dict]:
    """The last few rows for the console's READ-ONLY mirror.

    The content is exactly what was delivered — the `<<peer … untrusted:
    true>>` block — capped for display; the file keeps the whole record and
    `truncated` says when the card is showing less. Nothing here writes, and
    a message that is still being written cannot appear: the writer appends
    one flushed line at a time."""
    out: list[dict] = []
    for row in thread_read(directory, addr, limit):
        text = str(row.get("content") or "")
        out.append({"role": str(row.get("role") or ""),
                    "ts": row.get("ts"),
                    "content": text[:max(1, int(max_chars))],
                    "truncated": len(text) > max_chars})
    return out


def thread_summary(directory: str | Path, addr: str, *,
                   limit: int = THREAD_PREVIEW) -> dict:
    """{rows, last} for one thread, bounded (the card only ever needs "how
    many here" and "when was the newest"). Nothing parses a message body
    beyond the head it already stores."""
    rows = thread_read(directory, addr, limit)
    return {"rows": len(rows), "last": rows[-1]["ts"] if rows else 0}


def thread_append(directory: str | Path, addr: str, name: str,
                  text: str) -> Path:
    """One delivered message into the peer's thread (0600 by umask; the
    content is the wrapped untrusted block, so a later reader cannot mistake
    it for an owner turn)."""
    path = thread_path(directory, addr)
    if not path.exists():
        session.Session.create(path, {"model": ""})
    block = federation.peer_block(text, addr, name)
    session.Session(path).append({"role": "user", "name": "peer",
                                  "content": block["content"]})
    return path


# --------------------------------------------------------------- audit ----

def audit_append(directory: str | Path, line: str) -> None:
    """Append one audit line. A failure costs one sanitized stderr line and
    nothing else — the delivery it describes already happened (or did not)."""
    try:
        path = Path(directory) / AUDIT_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {str(line)[:400]}\n")
        if path.stat().st_size > AUDIT_MAX_BYTES:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            tmp = path.with_suffix(".tmp")
            tmp.write_text("\n".join(lines[-AUDIT_KEEP:]) + "\n", encoding="utf-8")
            os.replace(tmp, path)
    except OSError as e:  # noqa: BLE001 — type name only
        import sys
        sys.stderr.write(f"fedlink audit write failed err={type(e).__name__}\n")


def audit_tail(directory: str | Path, limit: int = 20) -> list[str]:
    """Newest-last raw lines for the console card (already value-free)."""
    try:
        text = (Path(directory) / AUDIT_NAME).read_text(encoding="utf-8",
                                                       errors="replace")
    except OSError:
        return []
    keep = max(1, min(int(limit or 20), 200))
    return text.splitlines()[-keep:]


# ----------------------------------------------------- host hint parsing ----

def split_host(hint: object, default_port: int) -> tuple[str, int] | None:
    """"host", "host:port", "[v6]:port" -> (host, port); None when the hint
    is not one dialable token (a host hint is owner-typed text, so this is a
    refusal, never a guess)."""
    text = str(hint or "").strip()
    if not text or len(text) > federation.HOST_MAX:
        return None
    port = int(default_port)
    host = text
    if text.startswith("["):
        end = text.find("]")
        if end <= 1:
            return None
        host = text[1:end]
        rest = text[end + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port = int(rest[1:])
    elif text.count(":") == 1:
        host, _, port_text = text.partition(":")
        if not port_text.isdigit():
            return None
        port = int(port_text)
    elif text.count(":") > 1:
        return None                  # a bare IPv6 needs brackets
    if not host or not federation.PORT_MIN <= port <= federation.PORT_MAX:
        return None
    allowed = HOST_CHARS | ({":"} if text.startswith("[") else set())
    if not set(host) <= allowed:
        return None
    return host, port


# ------------------------------------------------------------- framing ----

def _recv_exact(conn: socket.socket, n: int, *, eof_ok: bool = False) -> bytes:
    """Exactly `n` bytes or a refusal (a short read is a closed peer, never a
    half message)."""
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            if eof_ok and not buf:
                return b""
            raise LinkError("the connection closed mid-flight")
        buf.extend(chunk)
    return bytes(buf)


def _send_all(conn: socket.socket, data: bytes) -> None:
    conn.sendall(data)


def _read_frame(conn: socket.socket, recv) -> bytes | None:
    """One transport message, or None at a clean end of stream."""
    head = _recv_exact(conn, 4, eof_ok=True)
    if not head:
        return None
    (length,) = struct.unpack(">I", head)
    if length <= 0 or length > noise.MAX_FRAME + 32:
        raise noise.NoiseError("frame length out of range")
    body = _recv_exact(conn, length)
    message, _rest = noise.unframe(recv, head + body)
    return message


# ------------------------------------------------------------ listener ----

class Listener:
    """The inbound half: one port, one handshake per connection, at most
    `MAX_FRAMES` envelopes per connection. Nothing is shared with the
    dialer, so a dial never depends on the listener and vice versa."""

    def __init__(self, identity: dict, block: dict, *,
                 directory: str | Path | None = None,
                 max_connections: int = MAX_CONNECTIONS) -> None:
        self.identity = identity
        self.block = block
        self.directory = Path(directory) if directory is not None \
            else federation.state_dir()
        self.bucket = federation.RateBucket(int(block.get("rate_per_min") or 6))
        self.host = ""
        self.port = 0
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._slots = threading.Semaphore(max(1, int(max_connections)))

    # -- lifecycle -------------------------------------------------------
    def bind(self) -> int:
        """Bind and listen; returns the actual port. Raises OSError (the
        caller reports the errno name, never the address)."""
        host = str(self.block.get("listen_host") or "127.0.0.1")
        port = int(self.block.get("listen_port") or 42167)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            sock.listen(8)
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)                 # accept() polls the stop event
        self._sock = sock
        self.host, self.port = sock.getsockname()[:2]
        return int(self.port)

    def start(self) -> None:
        if self._sock is None:
            raise LinkError("bind() first")
        self._thread = threading.Thread(target=self._accept_loop,
                                        name="fed-link", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Close the port and WAIT for the accept loop to leave, so a caller
        that flips the setting off can assert the port is really gone (a
        listening socket another thread is blocked on stays reachable until
        that thread returns)."""
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=IO_TIMEOUT)

    def running(self) -> bool:
        return self._sock is not None and not self._stop.is_set()

    @property
    def bound(self) -> str:
        return f"{self.host}:{self.port}" if self._sock is not None else ""

    # -- accept ----------------------------------------------------------
    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                return
            try:
                conn, _peer = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                continue
            if not self._slots.acquire(blocking=False):
                audit_append(self.directory,
                             federation.audit_line("in", "", "conn", 0, "busy"))
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True,
                             name="fed-conn").start()

    # -- one connection --------------------------------------------------
    def _serve(self, conn: socket.socket) -> None:
        addr = ""
        outcome = "bad_handshake"
        nbytes = 0
        try:
            conn.settimeout(IO_TIMEOUT)
            state = noise.HandshakeState(self.identity["private"],
                                         initiator=False)
            flight1 = _recv_exact(conn, FLIGHT1_BYTES)
            nbytes += len(flight1)
            flight2 = state.step(flight1)
            _send_all(conn, flight2)
            flight3 = _recv_exact(conn, FLIGHT3_BYTES)
            nbytes += len(flight3)
            state.step(flight3)
            peer_public = state.peer_static()
            if not peer_public or not state.complete():
                outcome = "bad_handshake"
                return
            addr = federation.address_of(peer_public)
            row = federation.peer_row(self.block, addr)
            if row is None:
                outcome = "unknown_peer"
                return
            _send, recv = state.transport()
            outcome = "ok"
            for _ in range(MAX_FRAMES):
                try:
                    payload = _read_frame(conn, recv)
                except noise.NoiseError:
                    outcome = "bad_frame"
                    return
                if payload is None:
                    break
                nbytes += len(payload)
                outcome = self._deliver(payload, addr, peer_public, row)
            # the handler never answers: a bounce would confirm the port
        except (LinkError, noise.NoiseError):
            outcome = "bad_handshake" if not addr else "bad_frame"
        except OSError:
            outcome = "timeout"
        finally:
            try:
                conn.close()
            except OSError:
                pass
            self._slots.release()
            audit_append(self.directory,
                         federation.audit_line("in", addr, "conn", nbytes,
                                               outcome))

    # -- one envelope ----------------------------------------------------
    def _deliver(self, payload: bytes, addr: str, peer_public: bytes,
                 row: dict) -> str:
        """-> the outcome word for this envelope (also one audit line)."""
        def done(outcome: str, kind: str = "", nbytes: int = 0) -> str:
            audit_append(self.directory,
                         federation.audit_line("in", addr, kind, nbytes,
                                               outcome))
            return outcome

        if len(payload) > federation.ENVELOPE_MAX_BYTES:
            return done("oversized")
        try:
            envelope = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return done("shape")
        if not isinstance(envelope, dict):
            return done("shape")
        kind = str(envelope.get("kind") or "")[:8]
        if str(envelope.get("from") or "") != addr:
            # the envelope must claim the identity the handshake proved
            return done("wrong_from", kind, len(payload))
        if not self.bucket.allow(addr, time.time()):
            return done("rate", kind, len(payload))
        seen = federation.load_seen()
        result = federation.open_envelope(
            self.identity, envelope, peer_public, seen=seen,
            max_chars=int(self.block.get("max_message_chars")
                          or federation.TEXT_MAX_CHARS))
        if not result.get("ok"):
            return done(str(result.get("reason") or "shape"), kind, len(payload))
        federation.remember(result["id"])
        try:
            thread_append(self.directory, addr, str(row.get("name") or ""),
                          result["text"])
        except (OSError, federation.FedError):
            return done("store", kind, len(payload))
        return done("ok", kind, len(payload))


# ---------------------------------------------------------------- dialer ----

def dial(identity: dict | None, block: dict, addr: str, text: str, *,
         host: object = None, kind: str = "text",
         timeout: float = CONNECT_TIMEOUT,
         max_chars: int | None = None,
         directory: str | Path | None = None,
         now: float | None = None,
         msg_id: str | None = None) -> dict:
    """Send one message to one paired peer.

    -> {ok, reason, host, port, bytes}. Reasons are words (no_identity / off /
    unknown_peer / no_host / connect / handshake / identity / seal / send) and
    never carry a key, an address or the text. The owner (or a `/say`) is the
    only caller: no agent path reaches this function on its own.
    """
    def no(reason: str) -> dict:
        return {"ok": False, "reason": reason, "host": "", "port": 0,
                "bytes": 0}

    if not isinstance(identity, dict) or not identity.get("private"):
        return no("no_identity")
    if not federation.reachable(block):
        return no("off")
    if not federation.peer_row(block, addr):
        return no("unknown_peer")
    hint = host if host is not None else \
        (federation.peer_row(block, addr) or {}).get("host")
    parsed = split_host(hint, int(block.get("listen_port") or 42167))
    if parsed is None:
        return no("no_host")
    hostname, port = parsed
    folder = Path(directory) if directory is not None \
        else federation.state_dir()
    conn = None
    try:
        conn = socket.create_connection((hostname, port), timeout=timeout)
        conn.settimeout(IO_TIMEOUT)
        state = noise.HandshakeState(identity["private"], initiator=True)
        _send_all(conn, state.start())
        flight2 = _recv_exact(conn, FLIGHT2_BYTES)
        _send_all(conn, state.step(flight2))
        try:
            peer_public = federation.verify_handshake(state, addr)
        except federation.FedError:
            audit_append(folder, federation.audit_line("out", addr, "conn", 0,
                                                       "identity"))
            return no("identity")
        send, _recv = state.transport()
        try:
            envelope = federation.seal_envelope(
                identity, peer_public, addr, text, kind=kind, now=now,
                msg_id=msg_id,
                max_chars=int(max_chars or federation.TEXT_MAX_CHARS))
        except federation.FedError:
            return no("seal")
        payload = json.dumps(envelope, ensure_ascii=True,
                             separators=(",", ":"), sort_keys=True).encode()
        _send_all(conn, noise.frame(send, payload))
    except (LinkError, noise.NoiseError):
        audit_append(folder, federation.audit_line("out", addr, "conn", 0,
                                                   "handshake"))
        return no("handshake")
    except federation.FedError:
        return no("seal")
    except OSError:
        return no("connect")
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
    audit_append(folder, federation.audit_line("out", addr, kind,
                                               len(payload), "sent"))
    return {"ok": True, "reason": "", "host": hostname, "port": port,
            "bytes": len(payload)}


# -------------------------------------------------------------- activate ----

_lock = threading.Lock()
_listener: Listener | None = None


def _load_block() -> dict:
    try:
        stored = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return federation.parse_config(None)
    return federation.settings_block(stored)


def activate(settings: dict | None = None, *,
             directory: str | Path | None = None) -> dict:
    """Match the live listener to the settings block. Idempotent and
    fail-soft: a port already taken is reported, never raised, and turning
    federation off closes the port. Returns {enabled, bound, reason} — the
    status the console card renders."""
    global _listener
    block = federation.settings_block(settings) if settings is not None \
        else _load_block()
    with _lock:
        if _listener is not None:
            _listener.stop()
            _listener = None
        if not federation.reachable(block):
            return {"enabled": bool(block.get("enabled")), "bound": "",
                    "reason": "off" if not block.get("enabled") else "no_peers"}
        identity = federation.load_identity()
        if identity is None:
            return {"enabled": True, "bound": "", "reason": "no_identity"}
        listener = Listener(identity, block, directory=directory)
        try:
            listener.bind()
        except OSError as e:  # noqa: BLE001 — errno name only
            return {"enabled": True, "bound": "", "reason": type(e).__name__}
        listener.start()
        _listener = listener
        return {"enabled": True, "bound": listener.bound, "reason": ""}


def ensure(block: dict) -> dict:
    """Match the running listener to `block`; an unchanged block costs a dict
    compare and nothing else.

    The console calls this on every FRIENDS read, which is what makes a peer
    added from TELEGRAM (`/peer add` writes the same settings partition) reach
    the wire without a restart. It is idempotent, and a failed bind stays a
    failed bind (reported in `reason`, retried next read) rather than a
    half-open port."""
    with _lock:
        current = _listener.block if _listener is not None else None
        unchanged = (_listener is not None and current == block
                     and _listener.running())
    if unchanged:
        return status()
    return activate({"mycore": {"federation": block}})


def deactivate() -> None:
    global _listener
    with _lock:
        if _listener is not None:
            _listener.stop()
            _listener = None


def status() -> dict:
    """The live half of the FRIENDS card: is a port open, where, how many
    peers, and the last few value-free audit lines."""
    with _lock:
        listener = _listener
        bound = listener.bound if listener is not None else ""
        running = bool(listener is not None and listener.running())
    return {"bound": bound, "listening": running,
            "audit": audit_tail(federation.state_dir(), 6)}
