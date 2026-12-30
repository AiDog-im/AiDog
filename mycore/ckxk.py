"""CKX-K (im-CryptoKey) RP protocol helpers — pure standard library.

Protocol v0.5 / wire format 0x04, ported from the official zero-dependency
reference SDK (Apache-2.0, https://cryptokey.im/ckx/key/sdk/ckxk.esm.js) so
the console has no Node/WebCrypto runtime dependency. No cryptographic
invention: Ed25519 is RFC 8032, M/envelope bytes follow the SDK verbatim,
and the official negative/positive vectors are exercised in the core tests.

The RP identity is a stable HTTPS origin we own (`https://aidog.im`) because
the official protocol rejects non-HTTPS and IP-literal origins; the desktop
console stays local and never needs the network for pairing or approvals.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import struct

PROTO_VER = 4
MAGIC = "CKXK1"
ENVELOPE_MAGIC = "CKXKE1"
KIND_ENROLL = 1
KIND_LOGIN = 2
KIND_REVOKE = 3
DEFAULT_RP_ID = "aidog.im"
DEFAULT_ORIGIN = "https://aidog.im"
DEFAULT_LABEL = "AiDog"
ALGS = ["ed25519"]


class CkxkError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --------------------------------------------------------------- Ed25519 --
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x & 1:
        x = _P - x
    return x


_BY = 4 * pow(5, _P - 2, _P) % _P
_B = (_xrecover(_BY), _BY)
_ID = (0, 1)


def _add(p1, p2):
    x1, y1 = p1
    x2, y2 = p2
    den = _D * x1 * x2 * y1 * y2 % _P
    x3 = (x1 * y2 + x2 * y1) * pow(1 + den, _P - 2, _P) % _P
    y3 = (y1 * y2 + x1 * x2) * pow(1 - den, _P - 2, _P) % _P
    return (x3, y3)


def _mul(p, e: int):
    out = _ID
    addend = p
    while e > 0:
        if e & 1:
            out = _add(out, addend)
        addend = _add(addend, addend)
        e >>= 1
    return out


def _enc_point(p) -> bytes:
    x, y = p
    bits = y | ((x & 1) << 255)
    return bits.to_bytes(32, "little")


def _dec_point(data: bytes):
    if len(data) != 32:
        return None
    bits = int.from_bytes(data, "little")
    y = bits & ((1 << 255) - 1)
    if y >= _P:
        return None
    sign = (bits >> 255) & 1
    x = _xrecover(y)
    if (x * x * (1 + _D * y * y) - (y * y - 1)) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return (x, y)


def _secret_expand(seed: bytes):
    if len(seed) != 32:
        raise CkxkError("CKXK_BAD_KEY")
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(seed: bytes) -> bytes:
    a, _ = _secret_expand(seed)
    return _enc_point(_mul(_B, a))


def sign(seed: bytes, message: bytes) -> bytes:
    a, prefix = _secret_expand(seed)
    pub = _enc_point(_mul(_B, a))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % _L
    R = _enc_point(_mul(_B, r))
    k = int.from_bytes(hashlib.sha512(R + pub + message).digest(), "little") % _L
    S = (r + k * a) % _L
    return R + S.to_bytes(32, "little")


def verify(pub: bytes, message: bytes, sig: bytes) -> bool:
    if not isinstance(pub, (bytes, bytearray)) or len(pub) != 32:
        return False
    if not isinstance(sig, (bytes, bytearray)) or len(sig) != 64:
        return False
    A = _dec_point(bytes(pub))
    R = _dec_point(bytes(sig[:32]))
    if A is None or R is None:
        return False
    S = int.from_bytes(sig[32:], "little")
    if S >= _L:
        return False
    k = int.from_bytes(hashlib.sha512(bytes(sig[:32]) + bytes(pub) + message).digest(),
                       "little") % _L
    return _mul(_B, S) == _add(R, _mul(A, k))


# ------------------------------------------------------------- encodings --
def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def unb64u(text: str) -> bytes:
    if not isinstance(text, str):
        raise CkxkError("CKXK_BAD_BASE64")
    t = text.replace("-", "+").replace("_", "/")
    t += "=" * ((4 - len(t) % 4) % 4)
    try:
        return base64.b64decode(t, validate=True)
    except Exception:
        raise CkxkError("CKXK_BAD_BASE64") from None


_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def base32(data: bytes) -> str:
    bits = 0
    value = 0
    out = []
    for b in bytes(data):
        value = (value << 8) | b
        bits += 8
        while bits >= 5:
            out.append(_B32[(value >> (bits - 5)) & 31])
            bits -= 5
    if bits:
        out.append(_B32[(value << (5 - bits)) & 31])
    return "".join(out)


def fingerprint(pub: bytes) -> str:
    if not isinstance(pub, (bytes, bytearray)) or len(pub) != 32:
        raise CkxkError("CKXK_BAD_PUBLIC_KEY")
    b32 = base32(hashlib.sha256(bytes(pub)).digest())[:8]
    return f"{b32[:4]}-{b32[4:]}"


# -------------------------------------------------------------- protocol --
_HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_ORIGIN_RE = re.compile(r"^https://([^/?#@:]+)(?::(\d{1,5}))?$")


def assert_origin(origin, rp_id=None):
    if not isinstance(origin, str) or not origin or origin != origin.lower():
        raise CkxkError("CKXK_BAD_ORIGIN")
    try:
        origin.encode("ascii")
    except UnicodeEncodeError:
        raise CkxkError("CKXK_BAD_ORIGIN") from None
    if not all(0x20 <= ord(c) <= 0x7e for c in origin):
        raise CkxkError("CKXK_BAD_ORIGIN")
    m = _ORIGIN_RE.match(origin)
    if not m:
        raise CkxkError("CKXK_BAD_ORIGIN")
    host, port_s = m.group(1), m.group(2) or "443"
    if len(port_s) > 1 and port_s.startswith("0"):
        raise CkxkError("CKXK_BAD_ORIGIN")
    port = int(port_s)
    if port < 1 or port > 65535:
        raise CkxkError("CKXK_BAD_ORIGIN")
    if host.startswith("[") or host.count(":") or re.search(r"\d+\.\d+\.\d+\.\d+", host):
        raise CkxkError("CKXK_BAD_ORIGIN")
    if not _HOST_RE.match(host):
        raise CkxkError("CKXK_BAD_ORIGIN")
    if any(lbl.startswith("xn--") for lbl in host.split(".")):
        raise CkxkError("CKXK_IDN_UNSUPPORTED")
    if rp_id is not None and rp_id != host:
        raise CkxkError("CKXK_ORIGIN_RPID_MISMATCH")
    return host, port


def _f(data: bytes) -> bytes:
    if len(data) > 0xFFFFFFFF:
        raise CkxkError("CKXK_FIELD_TOO_LONG")
    return struct.pack(">I", len(data)) + data


def _f_u64(n: int) -> bytes:
    if isinstance(n, bool) or not isinstance(n, int) or n < 0 or n > 0xFFFFFFFFFFFFFFFF:
        raise CkxkError("CKXK_BAD_GENERATION")
    return _f(struct.pack(">Q", n))


def build_m(*, kind: int, rp_id: str, origin: str, cred_id: bytes,
            challenge: bytes, generation: int = 1) -> bytes:
    if kind not in (KIND_ENROLL, KIND_LOGIN, KIND_REVOKE):
        raise CkxkError("CKXK_BAD_KIND")
    if not isinstance(rp_id, str) or not rp_id:
        raise CkxkError("CKXK_BAD_RPID")
    assert_origin(origin, rp_id)
    if not isinstance(cred_id, (bytes, bytearray)) or len(cred_id) != 16:
        raise CkxkError("CKXK_BAD_CREDID")
    if not isinstance(challenge, (bytes, bytearray)) or len(challenge) != 32:
        raise CkxkError("CKXK_BAD_CHALLENGE")
    return b"".join([
        MAGIC.encode("ascii"), b"\x00", bytes([PROTO_VER, kind]),
        _f(rp_id.encode("ascii")), _f(origin.encode("ascii")),
        _f(bytes(cred_id)), _f(bytes(challenge)), _f_u64(generation),
    ])


def build_envelope(*, kind: int, origin: str, challenge: bytes,
                   sid: bytes | None = None) -> bytes:
    if kind not in (KIND_ENROLL, KIND_LOGIN, KIND_REVOKE):
        raise CkxkError("CKXK_BAD_KIND")
    assert_origin(origin)
    if not isinstance(challenge, (bytes, bytearray)) or len(challenge) != 32:
        raise CkxkError("CKXK_BAD_CHALLENGE")
    sid_b = b"" if sid is None else bytes(sid)
    if kind == KIND_ENROLL and len(sid_b) != 32:
        raise CkxkError("CKXK_BAD_SID")
    if kind != KIND_ENROLL and len(sid_b) != 0:
        raise CkxkError("CKXK_BAD_SID")
    return b"".join([
        ENVELOPE_MAGIC.encode("ascii"), b"\x00", bytes([PROTO_VER, kind]),
        _f(origin.encode("ascii")), _f(bytes(challenge)), _f(sid_b),
    ])


def sign_envelope(seed: bytes, fields: dict) -> bytes:
    return sign(seed, build_envelope(**fields))


def verify_assertion(*, public_key_raw: bytes, cred_id: bytes, rp_id: str,
                     origin: str, challenge: bytes, generation: int,
                     signature: bytes, expect_kind: int = KIND_LOGIN) -> bool:
    try:
        m = build_m(kind=expect_kind, rp_id=rp_id, origin=origin,
                    cred_id=cred_id, challenge=challenge, generation=generation)
    except CkxkError:
        return False
    return verify(public_key_raw, m, signature)


def verify_enrollment(**kw) -> bool:
    kw = dict(kw)
    if "nonce" in kw and "challenge" not in kw:
        kw["challenge"] = kw.pop("nonce")
    kw["expect_kind"] = KIND_ENROLL
    return verify_assertion(**kw)


# -------------------------------------------------- optional tx binding ---
TX_FIELDS = ("action", "resource", "amount", "nonce", "note")
TX_LIMITS = {"action": 64, "resource": 256, "amount": 64, "nonce": 64, "note": 200}
TX_ACTION_RE = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
_FORBIDDEN_RE = re.compile(
    "[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069\u2028\u2029]")
KNOWN_TX_ACTIONS = {
    "session": 0, "session.read": 0, "vault.read": 0, "vault.write": 0,
    "vault.export": 1, "credential.enroll": 1, "credential.revoke": 1,
    "device.add": 1, "device.remove": 1, "delegation.issue": 1,
    "source.disconnect": 1, "payout": 1, "backup.export": 1,
}


def canonical_tx(value) -> dict | None:
    """Canonical transaction copy per official SDK; None on any invalid input."""
    if not isinstance(value, dict):
        return None
    out = {}
    for key in TX_FIELDS:
        raw = value.get(key)
        if raw is None:
            continue
        if not isinstance(raw, (str, int, float)) or isinstance(raw, bool):
            return None
        text = str(raw).strip()
        if not text:
            continue
        if _FORBIDDEN_RE.search(text):
            return None
        if len(text.encode("utf-8")) > TX_LIMITS[key]:
            return None
        out[key] = text
    action = out.get("action")
    if not action or action not in KNOWN_TX_ACTIONS or not TX_ACTION_RE.match(action):
        return None
    return out


def tx_digest(tx: dict) -> bytes:
    canon = {k: tx[k] for k in TX_FIELDS if k in tx}
    text = json.dumps(canon, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).digest()


def challenge_from_tx(sid: bytes, digest: bytes) -> bytes:
    if len(sid) != 32 or len(digest) != 32:
        raise CkxkError("CKXK_BAD_CHALLENGE")
    return hashlib.sha256(bytes(sid) + bytes(digest)).digest()
