"""mycore.feddns — phase F5: `_aidog.<domain>` TXT discovery.

Design authority: docs/design/federation_design.md (D3), §6 F5. The whole
point of this module is what it does NOT do: there is no directory, no
registry, no server of ours. An owner who wants his install findable
publishes ONE TXT record on a domain he already owns:

    _aidog.example.com.  TXT  "v=1; addr=aidog:…; host=home.example; port=42167"

and this module turns that record into a HINT — an address and a place to
dial. It never pairs anybody: a pairing line (which carries the public key)
still has to arrive out of band, because DNS cannot vouch for a key. That is
the fail-closed reading of D3 and it is deliberate: publishing a record takes
minutes, and a hijacked or mistyped domain could otherwise pair an install
with a stranger forever.

Boundary, enforced by the F5 test walking the AST:

  * the SECOND module in this tree that opens a socket (the first is
    `mycore.fedlink`, TCP). This one speaks raw **UDP only**: one question,
    one response, at most `MAX_RESPONSE` bytes, to port 53 of the resolver in
    `/etc/resolv.conf` (or an address the caller passes — the test's fake
    resolver lives on loopback);
  * no TCP, no TLS, no HTTP, no `urllib`, no `subprocess`, no recursion
    beyond the resolver the machine already trusts — and no retry storm: one
    send, one receive, one bounded timeout;
  * the answer is a string list, never a live connection: nothing here can
    reach a peer, and nothing here can be reached by one.

Every refusal is a WORD (`bad_domain` / `no_resolver` / `timeout` /
`unreachable` / `truncated` / `nxdomain` / `servfail` / `refused` / `rcode` /
`no_record` / `bad_record`), never a partial guess. The word itself carries
no input; the answer also names the record that was asked for, because that
is the owner's own domain and he needs to see what was queried.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import struct

DNS_PORT = 53
DEFAULT_TIMEOUT = 3.0
MAX_RESPONSE = 512                 # a UDP TXT answer we accept, no more
RECORD_MAX = 512                   # one TXT record's whole text
NAME_MAX = 253
LABEL_MAX = 63
QTYPE_TXT = 16
QCLASS_IN = 1
RECORD_PREFIX = "_aidog."
RECORD_VERSION = "v=1"


class DnsError(ValueError):
    """A refusal with a one-word reason and no echo of the input."""

    def __init__(self, word: str):
        super().__init__(word)
        self.word = word


# ------------------------------------------------------------ the wire ----

def _labels(name: str) -> list[bytes]:
    """A hostname -> its wire labels. Refuses anything that is not one."""
    if not isinstance(name, str):
        raise DnsError("bad_domain")
    text = name.strip().rstrip(".")
    if not text or len(text) > NAME_MAX or text[0] == "." or ".." in text:
        raise DnsError("bad_domain")
    out = []
    for label in text.split("."):
        # ASCII letters, digits, hyphens and the one underscore the record
        # prefix needs; no IDN (a Unicode domain never leaves this machine
        # un-encoded, so it is refused rather than guessed at).
        if not label or len(label) > LABEL_MAX:
            raise DnsError("bad_domain")
        if label[0] == "-" or label[-1] == "-":
            raise DnsError("bad_domain")
        for ch in label:
            if not (ch.isascii() and (ch.isalnum() or ch in "-_")):
                raise DnsError("bad_domain")
        out.append(label.encode("ascii"))
    if len(text) + 2 > NAME_MAX:
        raise DnsError("bad_domain")
    return out


def build_query(name: str, ident: int, qtype: int = QTYPE_TXT) -> bytes:
    """One standard query packet (RD set, one question, nothing else)."""
    if not isinstance(ident, int) or isinstance(ident, bool) \
            or not 0 <= ident <= 0xFFFF:
        raise DnsError("bad_id")
    head = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0)
    body = b"".join(bytes((len(label),)) + label for label in _labels(name))
    return head + body + b"\x00" + struct.pack(">HH", qtype, QCLASS_IN)


def _read_name(raw: bytes, at: int) -> tuple[list[bytes], int]:
    """A possibly-compressed name -> (labels, offset after it)."""
    labels: list[bytes] = []
    jumped = 0
    here = at
    after = at
    while True:
        if here >= len(raw):
            raise DnsError("bad_response")
        length = raw[here]
        if length == 0:
            if not jumped:
                after = here + 1
            return labels, after
        if length & 0xC0 == 0xC0:
            if here + 1 >= len(raw):
                raise DnsError("bad_response")
            pointer = ((length & 0x3F) << 8) | raw[here + 1]
            if not jumped:
                after = here + 2
            jumped += 1
            if jumped > 8 or pointer >= len(raw):
                raise DnsError("bad_response")
            here = pointer
            continue
        if length & 0xC0:
            raise DnsError("bad_response")
        if here + 1 + length > len(raw):
            raise DnsError("bad_response")
        labels.append(raw[here + 1:here + 1 + length])
        here += 1 + length
        if len(labels) > 32:
            raise DnsError("bad_response")


def parse_response(raw: bytes, ident: int) -> list[str]:
    """The TXT strings in one answer section (concatenated per record)."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 12 \
            or len(raw) > MAX_RESPONSE:
        raise DnsError("bad_response")
    raw = bytes(raw)
    got_id, flags, qdcount, ancount, _ns, _ar = struct.unpack(">HHHHHH",
                                                              raw[:12])
    if got_id != ident or not flags & 0x8000:
        raise DnsError("bad_response")
    if flags & 0x0200:
        raise DnsError("truncated")
    rcode = flags & 0x000F
    if rcode == 3:
        raise DnsError("nxdomain")
    if rcode == 2:
        raise DnsError("servfail")
    if rcode == 5:
        raise DnsError("refused")
    if rcode:
        raise DnsError("rcode")
    at = 12
    for _ in range(qdcount):
        _name, at = _read_name(raw, at)
        at += 4
        if at > len(raw):
            raise DnsError("bad_response")
    texts: list[str] = []
    for _ in range(ancount):
        _name, at = _read_name(raw, at)
        if at + 10 > len(raw):
            raise DnsError("bad_response")
        rtype, rclass, _ttl, rdlen = struct.unpack(">HHIH", raw[at:at + 10])
        at += 10
        if at + rdlen > len(raw):
            raise DnsError("bad_response")
        data = raw[at:at + rdlen]
        at += rdlen
        if rtype != QTYPE_TXT or rclass != QCLASS_IN:
            continue
        chunks = []
        cursor = 0
        while cursor < len(data):
            size = data[cursor]
            cursor += 1
            if cursor + size > len(data):
                raise DnsError("bad_response")
            chunks.append(data[cursor:cursor + size])
            cursor += size
        try:
            text = b"".join(chunks).decode("utf-8")
        except UnicodeDecodeError:
            raise DnsError("bad_response") from None
        if len(text) > RECORD_MAX:
            raise DnsError("bad_record")
        texts.append(text)
    return texts


# --------------------------------------------------------- the resolver ----

def resolver_ip() -> str | None:
    """The first usable nameserver in /etc/resolv.conf, or None."""
    try:
        with open("/etc/resolv.conf", "r", encoding="utf-8",
                  errors="replace") as fh:
            for line in fh:
                bits = line.split()
                if len(bits) >= 2 and bits[0].lower() == "nameserver":
                    try:
                        ip = ipaddress.ip_address(bits[1])
                    except ValueError:
                        continue
                    return str(ip)
    except OSError:
        return None
    return None


def query_txt(name: str, *, resolver: str | None = None,
              port: int = DNS_PORT, timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """One UDP question to the resolver. Words on every failure path."""
    ident = int.from_bytes(os.urandom(2), "big")
    packet = build_query(name, ident)
    target = resolver if resolver is not None else resolver_ip()
    if not target:
        raise DnsError("no_resolver")
    try:
        ip = ipaddress.ip_address(str(target))
    except ValueError:
        raise DnsError("no_resolver") from None
    if isinstance(port, bool) or not isinstance(port, int) \
            or not 1 <= port <= 65535:
        raise DnsError("bad_port")
    family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout if timeout and timeout > 0 else DEFAULT_TIMEOUT)
        try:
            sock.sendto(packet, (str(ip), port))
        except OSError:
            raise DnsError("unreachable") from None
        try:
            raw, _peer = sock.recvfrom(MAX_RESPONSE)
        except socket.timeout:
            raise DnsError("timeout") from None
        except OSError:
            raise DnsError("unreachable") from None
    finally:
        try:
            sock.close()
        except OSError:
            pass
    return parse_response(raw, ident)


# ----------------------------------------------------------- the grammar ----

def parse_record(text: object) -> dict:
    """`v=1; addr=…; host=…; port=…` -> {addr, host, port}. Field-bounded,
    unknown keys ignored (a publisher may add his own), every refusal a word.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > RECORD_MAX:
        raise DnsError("bad_record")
    pairs: dict[str, str] = {}
    for chunk in text.split(";"):
        piece = chunk.strip()
        if not piece:
            continue
        key, sep, value = piece.partition("=")
        if not sep:
            raise DnsError("bad_record")
        key = key.strip().lower()
        if not key or not key.isascii() or len(key) > 24:
            raise DnsError("bad_record")
        if key in pairs:
            raise DnsError("bad_record")
        pairs[key] = value.strip()
    if pairs.get("v") != RECORD_VERSION.split("=", 1)[1]:
        raise DnsError("bad_version")
    addr = pairs.get("addr", "")
    if not addr:
        raise DnsError("no_addr")
    # The address grammar lives in one place (mycore.federation); a copy here
    # would drift, so the caller validates it — this module only says the
    # field is present and bounded.
    if len(addr) > 64 or any(c.isspace() for c in addr):
        raise DnsError("bad_addr")
    host = pairs.get("host", "")
    if host and (len(host) > 128 or any(c.isspace() for c in host)):
        raise DnsError("bad_host")
    port_text = pairs.get("port", "")
    port = 0
    if port_text:
        if not port_text.isdigit() or not port_text.isascii():
            raise DnsError("bad_port")
        port = int(port_text)
        if not 1024 <= port <= 65535:
            raise DnsError("bad_port")
    return {"addr": addr, "host": host, "port": port}


def discover(domain: str, *, resolver: str | None = None,
             port: int = DNS_PORT, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """A domain -> its `_aidog.` TXT candidates (or one refusal word).

    Returns {"ok": True, "name": "_aidog.<domain>", "candidates": [
    {"addr", "host", "port", "dial", "record"} …]} — `record` is the raw TXT
    text so the card can show exactly what was published, and `dial` is the
    token a peer row wants (`host:port`, or "" when the record names none).
    """
    text = str(domain or "").strip().rstrip(".")
    # An owner who pastes the full record name (or its documentation form)
    # is answering the same question: one prefix, not two.
    if text.lower().startswith(RECORD_PREFIX):
        text = text[len(RECORD_PREFIX):]
    try:
        labels = _labels(text)
    except DnsError as e:
        return {"ok": False, "word": e.word, "name": "", "candidates": []}
    name = RECORD_PREFIX + ".".join(label.decode("ascii") for label in labels)
    try:
        texts = query_txt(name, resolver=resolver, port=port, timeout=timeout)
    except DnsError as e:
        return {"ok": False, "word": e.word, "name": name, "candidates": []}
    found: list[dict] = []
    first_refusal = ""
    for text in texts:
        try:
            row = parse_record(text)
        except DnsError as e:
            first_refusal = first_refusal or e.word
            continue
        dial = row["host"]
        if dial and row["port"]:
            dial = f"{dial}:{row['port']}"
        found.append({"addr": row["addr"], "host": row["host"],
                      "port": row["port"], "dial": dial, "record": text})
    if not found:
        return {"ok": False, "word": first_refusal or "no_record",
                "name": name, "candidates": []}
    return {"ok": True, "word": "", "name": name, "candidates": found}
