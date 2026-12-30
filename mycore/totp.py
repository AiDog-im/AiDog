"""mycore.totp — RFC 6238 TOTP helper for AiDog light approvals.

Standard time-based one-time codes (HOTP RFC 4226 + TOTP RFC 6238), no third
party dependency. This module is pure: secret storage lives in the caller's
private store, and the caller decides the approval binding. Verification
accepts one time-step of clock drift and can reject a replayed time step when
the caller passes the last consumed step.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

DEFAULT_DIGITS = 6
DEFAULT_STEP = 30
DEFAULT_ALGORITHM = "SHA1"
ALGORITHMS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}


class TotpError(ValueError):
    """A refusal shown to the caller (bad secret/code/time)."""


def generate_secret(byte_count: int = 20) -> str:
    """Return a base32 secret (20 random bytes by default, RFC recommended)."""
    n = int(byte_count)
    if n < 10 or n > 64:
        raise TotpError("byte_count must be within 10..64")
    return base64.b32encode(secrets.token_bytes(n)).decode("ascii").rstrip("=")


def normalize_secret(secret: object) -> str:
    if not isinstance(secret, str):
        raise TotpError("secret must be a string")
    cleaned = "".join(ch for ch in secret.upper() if ch not in " -\t\r\n")
    if not cleaned:
        raise TotpError("secret is empty")
    pad = "=" * ((8 - len(cleaned) % 8) % 8)
    try:
        raw = base64.b32decode(cleaned + pad, casefold=True)
    except Exception:
        raise TotpError("secret is not valid base32") from None
    if len(raw) < 10:
        raise TotpError("secret is too short")
    return cleaned


def _int_value(raw: object, label: str, lo: int, hi: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not lo <= raw <= hi:
        raise TotpError(f"{label} must be an integer in {lo}..{hi}")
    return raw


def _algo(name: object) -> tuple[str, object]:
    key = str(name or DEFAULT_ALGORITHM).upper().replace("-", "")
    if key not in ALGORITHMS:
        raise TotpError("algorithm must be SHA1|SHA256|SHA512")
    return key, ALGORITHMS[key]


def code_at_step(secret: str, counter: int, *, digits: int = DEFAULT_DIGITS,
                  algorithm: str = DEFAULT_ALGORITHM) -> str:
    """HOTP value for one integer counter (RFC 4226 dynamic truncation)."""
    sec = normalize_secret(secret)
    step = int(counter)
    if step < 0:
        raise TotpError("counter must be non-negative")
    d = _int_value(digits, "digits", 6, 8)
    _name, fn = _algo(algorithm)
    pad = "=" * ((8 - len(sec) % 8) % 8)
    key = base64.b32decode(sec + pad, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), fn).digest()
    offset = digest[-1] & 0x0F
    binary = ((digest[offset] & 0x7F) << 24) | \
             ((digest[offset + 1] & 0xFF) << 16) | \
             ((digest[offset + 2] & 0xFF) << 8) | \
             (digest[offset + 3] & 0xFF)
    return str(binary % (10 ** d)).zfill(d)


def code(secret: str, *, at: float | None = None, step: int = DEFAULT_STEP,
         digits: int = DEFAULT_DIGITS,
         algorithm: str = DEFAULT_ALGORITHM) -> str:
    """Current (or supplied time's) TOTP code."""
    step_s = _int_value(step, "step", 1, 300)
    stamp = time.time() if at is None else float(at)
    if stamp < 0:
        raise TotpError("at must be non-negative")
    return code_at_step(secret, int(stamp // step_s), digits=digits,
                        algorithm=algorithm)


def normalize_code(raw: object, digits: int = DEFAULT_DIGITS) -> str:
    if isinstance(raw, bool) or raw is None:
        raise TotpError("code must be digits")
    text = str(raw).strip().replace(" ", "").replace("-", "")
    if len(text) != digits or not text.isdigit():
        raise TotpError(f"code must be {digits} digits")
    return text


def verify(secret: str, raw_code: object, *, at: float | None = None,
           step: int = DEFAULT_STEP, digits: int = DEFAULT_DIGITS,
           algorithm: str = DEFAULT_ALGORITHM, window: int = 1,
           last_step: int | None = None) -> dict:
    """Check one code with +/- window steps; reject a replayed step.

    Returns {"ok": bool, "matched_step": int|null, "delta": int|null,
    "error": str}. The caller stores matched_step as last_step for one-time
    use within the same or earlier time step.
    """
    step_s = _int_value(step, "step", 1, 300)
    d = _int_value(digits, "digits", 6, 8)
    w = _int_value(window, "window", 0, 5)
    stamp = time.time() if at is None else float(at)
    if stamp < 0:
        raise TotpError("at must be non-negative")
    try:
        candidate = normalize_code(raw_code, d)
        sec = normalize_secret(secret)
    except TotpError as exc:
        return {"ok": False, "matched_step": None, "delta": None,
                "error": str(exc)}
    now_step = int(stamp // step_s)
    for delta in range(-w, w + 1):
        target = now_step + delta
        if target < 0:
            continue
        expected = code_at_step(sec, target, digits=d, algorithm=algorithm)
        if hmac.compare_digest(expected, candidate):
            if last_step is not None and target <= int(last_step):
                return {"ok": False, "matched_step": None, "delta": None,
                        "error": "code already used"}
            return {"ok": True, "matched_step": target, "delta": delta,
                    "error": ""}
    return {"ok": False, "matched_step": None, "delta": None,
            "error": "code did not match"}


def seconds_remaining(*, at: float | None = None,
                      step: int = DEFAULT_STEP) -> int:
    step_s = _int_value(step, "step", 1, 300)
    stamp = time.time() if at is None else float(at)
    if stamp < 0:
        raise TotpError("at must be non-negative")
    return int(step_s - (stamp % step_s))


def otpauth_uri(secret: str, *, issuer: str = "AiDog",
                account: str = "owner", digits: int = DEFAULT_DIGITS,
                step: int = DEFAULT_STEP,
                algorithm: str = DEFAULT_ALGORITHM) -> str:
    """Provisioning URI for authenticator apps (contains the secret)."""
    sec = normalize_secret(secret)
    d = _int_value(digits, "digits", 6, 8)
    s = _int_value(step, "step", 1, 300)
    algo, _fn = _algo(algorithm)
    iss = str(issuer or "AiDog").strip()[:64] or "AiDog"
    acct = str(account or "owner").strip()[:64] or "owner"
    label = urllib.parse.quote(f"{iss}:{acct}", safe="")
    query = urllib.parse.urlencode({
        "secret": sec, "issuer": iss, "algorithm": algo,
        "digits": d, "period": s})
    return f"otpauth://totp/{label}?{query}"


# ------------------------------------------------------------------ state --
ENROLL_FILE = "totp.json"


def _state_path(state_dir=None):
    from pathlib import Path
    from lib import profile_paths as pp
    base = Path(state_dir) if state_dir is not None else pp.state_dir(
        Path(__file__).resolve().parent.parent)
    return base / "auth" / ENROLL_FILE


def read_state(state_dir=None) -> dict:
    """Read the small enrollment state (no secret; safe defaults)."""
    import json
    path = _state_path(state_dir)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"enabled": False, "pending": False, "last_step": None,
                "updated_at": 0.0}
    if not isinstance(doc, dict):
        return {"enabled": False, "pending": False, "last_step": None,
                "updated_at": 0.0}
    last = doc.get("last_step")
    return {"enabled": doc.get("enabled") is True,
            "pending": doc.get("pending") is True,
            "last_step": int(last) if isinstance(last, int) and not isinstance(last, bool) else None,
            "updated_at": float(doc.get("updated_at") or 0.0)}


def write_state(doc: dict, state_dir=None) -> None:
    """Write the enrollment state atomically with mode 0600."""
    import json
    import os
    path = _state_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".tmp")
    payload = json.dumps({
        "enabled": bool(doc.get("enabled")),
        "pending": bool(doc.get("pending")),
        "last_step": doc.get("last_step"),
        "updated_at": float(doc.get("updated_at") or time.time()),
    }, ensure_ascii=False)
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def enrollment_status(secret_read, state_dir=None) -> dict:
    """Presence-only status: never returns the secret or provisioning URI."""
    state = read_state(state_dir)
    try:
        secret = secret_read() or ""
        configured = bool(normalize_secret(secret)) if secret else False
    except Exception:  # noqa: BLE001
        secret = ""
        configured = False
    return {"configured": configured, "pending": bool(state.get("pending")),
            "enabled": bool(state.get("enabled") and configured),
            "digits": DEFAULT_DIGITS, "period": DEFAULT_STEP,
            "issuer": "AiDog", "account": "owner"}


def enroll(secret_write, state_dir=None, *, issuer: str = "AiDog",
           account: str = "owner", replace: bool = False,
           now: float | None = None) -> dict:
    """Generate a fresh secret, persist it via the callback, return URI once."""
    state = read_state(state_dir)
    if state.get("enabled") and not replace:
        raise TotpError("totp is already enabled")
    secret = generate_secret()
    try:
        secret_write(secret)
    except Exception as exc:  # noqa: BLE001
        raise TotpError(f"could not store secret: {type(exc).__name__}") from None
    uri = otpauth_uri(secret, issuer=issuer, account=account)
    write_state({"enabled": False, "pending": True, "last_step": None,
                 "updated_at": time.time() if now is None else float(now)},
                state_dir=state_dir)
    return {"ok": True, "pending": True, "enabled": False, "uri": uri,
            "issuer": issuer, "account": account}


def confirm(secret_read, raw_code, state_dir=None, *, now: float | None = None,
            window: int = 1) -> dict:
    """Verify a code against the stored secret, enable and consume its step."""
    try:
        secret = secret_read() or ""
        normalize_secret(secret)
    except TotpError:
        return {"ok": False, "error": "totp is not set up"}
    state = read_state(state_dir)
    result = verify(secret, raw_code, at=now, window=window,
                    last_step=state.get("last_step"))
    if not result.get("ok"):
        return result
    state.update({"enabled": True, "pending": False,
                  "last_step": result.get("matched_step"),
                  "updated_at": time.time() if now is None else float(now)})
    write_state(state, state_dir=state_dir)
    return {**result, "enabled": True}


def disable(secret_write, state_dir=None, *, now: float | None = None) -> dict:
    """Remove the stored secret and state (leaves TOTP off)."""
    try:
        secret_write("")
    except Exception as exc:  # noqa: BLE001
        raise TotpError(f"could not clear secret: {type(exc).__name__}") from None
    write_state({"enabled": False, "pending": False, "last_step": None,
                 "updated_at": time.time() if now is None else float(now)},
                state_dir=state_dir)
    return {"ok": True, "enabled": False}
