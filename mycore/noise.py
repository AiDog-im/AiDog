"""mycore.noise — Noise_XX_25519_ChaChaPoly_SHA256, and the transport framing.

Design authority: docs/design/federation_design.md (D2, §2). This is the
**F2a** half of phase F2: the protocol state machine and the framing, with no
socket in sight (the listener/dialer are F2b, deliberately split so the
protocol can be proven against vectors and against itself before any port
opens).

What is here:

  * `HKDF` / `SymmetricState` / `HandshakeState` — the Noise spec's primitives
    verbatim, over `mycore.fedcrypto` (X25519, ChaCha20-Poly1305, SHA-256).
  * The **XX** pattern: `-> e`, `<- e, ee, s, es`, `-> s, se`. XX proves
    possession of the static key (the peer's static only decrypts if it holds
    the private half), gives forward secrecy per session and needs no PKI.
  * `Prologue = b"aidog/fed/2"`: a version mismatch cannot silently
    interoperate — the handshake hash diverges and the first frame fails.
  * `frame()` / `unframe()` — length-prefixed transport messages with the
    Noise nonce (a 4-byte zero prefix + a 64-bit little-endian counter), so a
    replayed or reordered frame fails its tag instead of being accepted twice.

Honest limits: hand-written cryptography (RFC vectors for the primitives,
self-consistency and refusal tests for the protocol), **not audited**; no
padding, no length hiding, no metadata protection — a courier or an observer
sees sizes and timing, which the capability doc states plainly.

No socket, no thread, no clock, no I/O: bytes in, bytes out.
"""
from __future__ import annotations

import hashlib
import hmac
import struct

from . import fedcrypto

PROTOCOL_NAME = b"Noise_XX_25519_ChaChaPoly_SHA256"
PROLOGUE = b"aidog/fed/2"
HASHLEN = 32
MAX_FRAME = 65535


class NoiseError(Exception):
    """Protocol violation (a bad pattern step, a failed tag, an oversized
    frame). The message names the STEP, never key material."""


def _hash(*parts: bytes) -> bytes:
    h = hashlib.sha256()
    for part in parts:
        h.update(part)
    return h.digest()


def hkdf(ck: bytes, ikm: bytes, n: int = 2) -> list[bytes]:
    """Noise's HKDF: HMAC-SHA256 chain, `n` outputs (n in 1..3)."""
    if not 1 <= n <= 3:
        raise NoiseError("hkdf output count out of range")
    temp = hmac.new(ck, ikm, hashlib.sha256).digest()
    out = [hmac.new(temp, b"\x01", hashlib.sha256).digest()]
    for i in range(1, n):
        out.append(hmac.new(temp, out[-1] + bytes([i + 1]),
                            hashlib.sha256).digest())
    return out[:n]


def _nonce(counter: int) -> bytes:
    """96-bit AEAD nonce: 4 zero bytes + the 64-bit little-endian counter."""
    return b"\x00" * 4 + struct.pack("<Q", counter & 0xFFFFFFFFFFFFFFFF)


class CipherState:
    """One direction's AEAD key + nonce counter."""

    __slots__ = ("k", "n")

    def __init__(self, key: bytes | None = None) -> None:
        self.k = key
        self.n = 0

    def has_key(self) -> bool:
        return self.k is not None

    def encrypt(self, ad: bytes, plaintext: bytes) -> bytes:
        if self.k is None:
            return plaintext
        if self.n >= 0xFFFFFFFFFFFFFFFF:
            raise NoiseError("nonce exhausted")
        out = fedcrypto.aead_seal(self.k, _nonce(self.n), plaintext, ad)
        self.n += 1
        return out

    def decrypt(self, ad: bytes, ciphertext: bytes) -> bytes:
        if self.k is None:
            return ciphertext
        if self.n >= 0xFFFFFFFFFFFFFFFF:
            raise NoiseError("nonce exhausted")
        plain = fedcrypto.aead_open(self.k, _nonce(self.n), ciphertext, ad)
        if plain is None:
            raise NoiseError("frame failed its tag")
        self.n += 1
        return plain


class SymmetricState:
    """`ck` (chaining key) + `h` (handshake hash) + the current cipher."""

    def __init__(self, protocol_name: bytes = PROTOCOL_NAME) -> None:
        if len(protocol_name) <= HASHLEN:
            pad = protocol_name + b"\x00" * (HASHLEN - len(protocol_name))
        else:
            pad = _hash(protocol_name)
        self.ck = pad
        self.h = pad

    def mix_hash(self, data: bytes) -> None:
        self.h = _hash(self.h, data)

    def mix_key(self, ikm: bytes) -> None:
        out = hkdf(self.ck, ikm, 2)
        self.ck, temp = out[0], out[1]
        self.cipher = CipherState(temp)

    cipher: CipherState

    def encrypt_and_hash(self, plaintext: bytes) -> bytes:
        c = self.cipher.encrypt(self.h, plaintext)
        self.h = _hash(self.h, c)
        return c

    def decrypt_and_hash(self, ciphertext: bytes) -> bytes:
        p = self.cipher.decrypt(self.h, ciphertext)
        self.h = _hash(self.h, ciphertext)
        return p

    def split(self) -> tuple[CipherState, CipherState]:
        out = hkdf(self.ck, b"", 2)
        return CipherState(out[0]), CipherState(out[1])


class HandshakeState:
    """One side of an XX handshake. `initiator=True` speaks first.

    The caller supplies the static keypair and (for the responder) nothing
    else; both sides call `start()` / `step()` with the peer's bytes and get
    the bytes to send back. `complete()` is true after the third flight.
    """

    def __init__(self, static_private: bytes, *, initiator: bool,
                 prologue: bytes = PROLOGUE) -> None:
        if len(static_private) != 32:
            raise NoiseError("static key must be 32 bytes")
        self.initiator = bool(initiator)
        self.s_priv = static_private
        self.s_pub = fedcrypto.public_key(static_private)
        self.sym = SymmetricState()
        self.sym.cipher = CipherState()
        self.sym.mix_hash(prologue)
        self.e_priv: bytes | None = None
        self.e_pub: bytes | None = None
        self.re: bytes | None = None
        self.rs: bytes | None = None      # the peer's static public key
        self.cs1: CipherState | None = None
        self.cs2: CipherState | None = None
        self._step = 0
        self._started = False

    # -- flights ---------------------------------------------------------
    def start(self) -> bytes:
        """Initiator's first message: `-> e`."""
        if not self.initiator or self._started:
            raise NoiseError("start() is the initiator's first flight only")
        self._started = True
        self._step = 1
        self.e_priv = _new_ephemeral()
        self.e_pub = fedcrypto.public_key(self.e_priv)
        self.sym.mix_hash(self.e_pub)
        return self.e_pub

    def step(self, payload: bytes) -> bytes:
        """Consume the peer's flight, return this side's next (b"" when the
        handshake ends after this flight)."""
        if self._step == 0:
            if self.initiator:
                raise NoiseError("the initiator must start()")
            self._step = 1                      # responder reads `e`
        if self._step == 1:
            if self.initiator:
                # <- e, ee, s, es
                if len(payload) < 32:
                    raise NoiseError("flight 2 is too short")
                self.re = payload[:32]
                self.sym.mix_hash(self.re)
                self.sym.mix_key(fedcrypto.shared_secret(self.e_priv, self.re))
                # order matters: `s` is encrypted under the ee key, `es`
                # mixes in only AFTER the static has been read
                self.rs = self.sym.decrypt_and_hash(payload[32:])
                if len(self.rs) != 32:
                    raise NoiseError("peer static key is not 32 bytes")
                # `es` = DH(initiator ephemeral, responder static) — it needs
                # the static just read, so it comes after the decrypt
                self.sym.mix_key(fedcrypto.shared_secret(self.e_priv, self.rs))
                self._step = 3
                # -> s, se
                out = self.sym.encrypt_and_hash(self.s_pub)
                self.sym.mix_key(self._dh(self.s_priv, self.re))      # se
                self.cs1, self.cs2 = self.sym.split()
                return out
            # responder: `-> e`
            self.e_pub = payload[:32]
            if len(self.e_pub) != 32:
                raise NoiseError("flight 1 is too short")
            self.sym.mix_hash(self.e_pub)
            self._step = 2
            self.e_priv = _new_ephemeral()
            self.sym.mix_hash(fedcrypto.public_key(self.e_priv))
            self.sym.mix_key(fedcrypto.shared_secret(self.e_priv, self.e_pub))
            enc_s = self.sym.encrypt_and_hash(self.s_pub)
            self.sym.mix_key(fedcrypto.shared_secret(self.s_priv, self.e_pub))
            return fedcrypto.public_key(self.e_priv) + enc_s
        if self._step == 2:
            # responder reads `-> s, se` and the handshake ends here
            self.rs = self.sym.decrypt_and_hash(payload)
            if len(self.rs) != 32:
                raise NoiseError("peer static key is not 32 bytes")
            # `se` = DH(initiator static, responder ephemeral): the responder
            # holds its own ephemeral and the peer's static it just read.
            self.sym.mix_key(self._dh(self.e_priv, self.rs))           # se
            self.cs1, self.cs2 = self.sym.split()
            self._step = 4
            return b""
        raise NoiseError("the handshake already ended")

    # -- results ---------------------------------------------------------
    def complete(self) -> bool:
        return self._step >= 3 and self.cs1 is not None and self.cs2 is not None

    def handshake_hash(self) -> bytes:
        return self.sym.h

    def peer_static(self) -> bytes | None:
        return self.rs

    def transport(self) -> tuple[CipherState, CipherState]:
        """(send, receive) for this side."""
        if not self.complete():
            raise NoiseError("the handshake is not complete")
        return (self.cs1, self.cs2) if self.initiator else (self.cs2, self.cs1)

    @staticmethod
    def _dh(private: bytes | None, public: bytes | None) -> bytes:
        if private is None or public is None:
            raise NoiseError("an ephemeral key is missing")
        return fedcrypto.shared_secret(private, public)


def _new_ephemeral() -> bytes:
    import os
    return os.urandom(32)


# --------------------------------------------------------------- framing ---

def frame(send: CipherState, plaintext: bytes) -> bytes:
    """One transport message: 4-byte length + the AEAD frame."""
    if not send.has_key():
        raise NoiseError("no transport key yet")
    if len(plaintext) > MAX_FRAME:
        raise NoiseError("message exceeds the frame bound")
    body = send.encrypt(b"", plaintext)
    return struct.pack(">I", len(body)) + body


def unframe(recv: CipherState, stream: bytes) -> tuple[bytes, bytes]:
    """(message, rest) — a replayed, reordered or truncated frame raises
    instead of yielding half a message."""
    if not recv.has_key():
        raise NoiseError("no transport key yet")
    if len(stream) < 4:
        raise NoiseError("frame header is incomplete")
    (length,) = struct.unpack(">I", stream[:4])
    if length <= 0 or length > MAX_FRAME + 32:
        raise NoiseError("frame length out of range")
    if len(stream) < 4 + length:
        raise NoiseError("frame body is incomplete")
    body = stream[4:4 + length]
    return recv.decrypt(b"", body), stream[4 + length:]
