"""mycore.fedcrypto — the three primitives cross-instance federation needs.

Design authority: docs/design/federation_design.md (D2). Stdlib only — the
repo decree is "no dependencies", so the three primitives the Noise_XX
handshake and the envelope format need are implemented here:

  * X25519 (RFC 7748) — the static/ephemeral Diffie-Hellman;
  * ChaCha20-Poly1305 AEAD (RFC 8439) — one authenticated cipher for the
    handshake frames and for envelopes;
  * HKDF-SHA256 (RFC 5869) — key separation.

**Hand-written cryptography, verified against the RFCs' own test vectors and
NOT audited by a cryptographer.** It protects a chat between two owners; it
is not sold as protecting state secrets. If a dependency ever becomes
acceptable, `cryptography`'s X25519/ChaCha20Poly1305 drops in behind these
three function names with no protocol change.

Every function here is pure: bytes in, bytes out, no I/O, no globals, no
logging. Constant-time comparison is used wherever a tag is checked.
"""
from __future__ import annotations

import hashlib
import hmac
import struct

P25519 = (1 << 255) - 19
A24 = 121665


# --------------------------------------------------------------- X25519 ----

def x25519(private: bytes, public: bytes) -> bytes:
    """RFC 7748 scalar multiplication (Montgomery ladder).

    `private` is 32 bytes (clamped internally), `public` the 32-byte
    u-coordinate (its top bit is masked). Returns the 32-byte shared point.
    An all-zero output is what RFC 7748 calls a "contributory" failure; the
    caller refuses it (see `shared_secret`)."""
    if len(private) != 32 or len(public) != 32:
        raise ValueError("x25519 needs 32-byte inputs")
    k = bytearray(private)
    k[0] &= 248
    k[31] &= 127
    k[31] |= 64
    kk = int.from_bytes(k, "little")
    x1 = int.from_bytes(public, "little") & ((1 << 255) - 1)
    x2, z2 = 1, 0
    x3, z3 = x1, 1
    swap = 0
    for t in range(254, -1, -1):
        kt = (kk >> t) & 1
        swap ^= kt
        if swap:
            x2, x3 = x3, x2
            z2, z3 = z3, z2
        swap = kt
        a = (x2 + z2) % P25519
        aa = a * a % P25519
        b = (x2 - z2) % P25519
        bb = b * b % P25519
        e = (aa - bb) % P25519
        c = (x3 + z3) % P25519
        d = (x3 - z3) % P25519
        da = d * a % P25519
        cb = c * b % P25519
        x3 = pow(da + cb, 2, P25519)
        z3 = x1 * pow(da - cb, 2, P25519) % P25519
        x2 = aa * bb % P25519
        z2 = e * (aa + A24 * e) % P25519
    if swap:
        x2, x3 = x3, x2
        z2, z3 = z3, z2
    return (x2 * pow(z2, P25519 - 2, P25519) % P25519).to_bytes(32, "little")


BASE_POINT = (9).to_bytes(32, "little")


def public_key(private: bytes) -> bytes:
    """The public half of a 32-byte private key."""
    return x25519(private, BASE_POINT)


def shared_secret(private: bytes, peer_public: bytes) -> bytes:
    """X25519 shared point, refusing the all-zero result (RFC 7748 §6.1)."""
    out = x25519(private, peer_public)
    if out == b"\x00" * 32:
        raise ValueError("x25519 produced the zero point")
    return out


# ---------------------------------------------------------------- HKDF -----

def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes = b"", length: int = 32) -> bytes:
    """RFC 5869 extract-then-expand. `salt` may be empty (zeros are used)."""
    if not 0 < length <= 255 * 32:
        raise ValueError("hkdf length out of range")
    prk = hmac.new(salt or b"\x00" * 32, ikm, hashlib.sha256).digest()
    out = b""
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]),
                         hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


# --------------------------------------------------------------- ChaCha ----

_M32 = 0xFFFFFFFF


def _rotl(v: int, c: int) -> int:
    return ((v << c) & _M32) | (v >> (32 - c))


def _quarter(s: list, a: int, b: int, c: int, d: int) -> None:
    s[a] = (s[a] + s[b]) & _M32
    s[d] = _rotl(s[d] ^ s[a], 16)
    s[c] = (s[c] + s[d]) & _M32
    s[b] = _rotl(s[b] ^ s[c], 12)
    s[a] = (s[a] + s[b]) & _M32
    s[d] = _rotl(s[d] ^ s[a], 8)
    s[c] = (s[c] + s[d]) & _M32
    s[b] = _rotl(s[b] ^ s[c], 7)


def chacha20_block(key: bytes, counter: int, nonce: bytes) -> bytes:
    """One 64-byte keystream block (RFC 8439 §2.3, 12-byte nonce)."""
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError("chacha20 needs a 32-byte key and a 12-byte nonce")
    state = [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574]
    state += list(struct.unpack("<8I", key))
    state += [counter & _M32]
    state += list(struct.unpack("<3I", nonce))
    work = list(state)
    for _ in range(10):
        _quarter(work, 0, 4, 8, 12)
        _quarter(work, 1, 5, 9, 13)
        _quarter(work, 2, 6, 10, 14)
        _quarter(work, 3, 7, 11, 15)
        _quarter(work, 0, 5, 10, 15)
        _quarter(work, 1, 6, 11, 12)
        _quarter(work, 2, 7, 8, 13)
        _quarter(work, 3, 4, 9, 14)
    return struct.pack("<16I", *[(work[i] + state[i]) & _M32
                                 for i in range(16)])


def chacha20_xor(key: bytes, nonce: bytes, data: bytes,
                 counter: int = 1) -> bytes:
    """XOR `data` with the ChaCha20 keystream (counter starts at 1 inside the
    AEAD construction; the block-0 keystream is the Poly1305 key)."""
    out = bytearray(len(data))
    for offset in range(0, len(data), 64):
        block = chacha20_block(key, counter + offset // 64, nonce)
        chunk = data[offset:offset + 64]
        for i, byte in enumerate(chunk):
            out[offset + i] = byte ^ block[i]
    return bytes(out)


def poly1305(key: bytes, msg: bytes) -> bytes:
    """RFC 8439 §2.5 one-time authenticator."""
    if len(key) != 32:
        raise ValueError("poly1305 needs a 32-byte key")
    r = int.from_bytes(key[:16], "little")
    r &= 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    s = int.from_bytes(key[16:], "little")
    prime = (1 << 130) - 5
    acc = 0
    for i in range(0, len(msg), 16):
        chunk = msg[i:i + 16]
        acc = (acc + int.from_bytes(chunk + b"\x01", "little")) * r % prime
    return ((acc + s) % (1 << 128)).to_bytes(16, "little")


def _pad16(data: bytes) -> bytes:
    return data + b"\x00" * ((16 - len(data) % 16) % 16)


def _poly_key(key: bytes, nonce: bytes) -> bytes:
    return chacha20_block(key, 0, nonce)[:32]


def aead_seal(key: bytes, nonce: bytes, plaintext: bytes,
              aad: bytes = b"") -> bytes:
    """ChaCha20-Poly1305 seal (RFC 8439 §2.8) -> ciphertext || 16-byte tag."""
    if len(nonce) != 12:
        raise ValueError("aead needs a 12-byte nonce")
    ct = chacha20_xor(key, nonce, plaintext, counter=1)
    mac = _pad16(aad) + _pad16(ct) + struct.pack("<Q", len(aad)) \
        + struct.pack("<Q", len(ct))
    return ct + poly1305(_poly_key(key, nonce), mac)


def aead_open(key: bytes, nonce: bytes, sealed: bytes,
              aad: bytes = b"") -> bytes | None:
    """Constant-time verify + decrypt. None means "refused" (never a partial
    answer) — tampering, a wrong key and a truncated frame are one outcome."""
    if len(nonce) != 12 or len(sealed) < 16:
        return None
    ct, tag = sealed[:-16], sealed[-16:]
    mac = _pad16(aad) + _pad16(ct) + struct.pack("<Q", len(aad)) \
        + struct.pack("<Q", len(ct))
    if not hmac.compare_digest(tag, poly1305(_poly_key(key, nonce), mac)):
        return None
    return chacha20_xor(key, nonce, ct, counter=1)


def fingerprint(data: bytes, chars: int = 8) -> str:
    """Short, non-secret label for a log line (never the value itself)."""
    return hashlib.sha256(data).hexdigest()[:max(4, int(chars))]
