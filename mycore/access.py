"""mycore.access — owner auth, guest mode, session lock, local-only boundary.

State: ``<state>/access/access.json`` (0600, atomic writes), archived
conversations under ``<state>/access/archive/`` (0600 files), and an internal
channel token at ``<state>/access/internal.token`` (0600). Secrets (owner
password, remote passphrase) are stored only as salted PBKDF2-HMAC-SHA256
hashes; plaintext values are never written, echoed or masked partially
(``mask_secret`` always returns a fixed mask).

Contracts:
  * optional owner auth: auth mode off/optional/required; when auth is on,
    unauthenticated callers are guests limited to chat + safe_read, while
    files/commands/desktop/memory require authentication. Access checks read
    the live state each time, so locking/logging out takes effect immediately
    even while a background task is busy.
  * session self-lock: ``lock_session`` blocks every input and hides the
    conversation view; ``engage_offline`` archives the current conversation
    and switches the next turn to offline/locked; ``unlock_session`` needs
    the owner password (when set).
  * local-only by default: non-loopback connections are refused unless remote
    access was explicitly enabled with a passphrase; foreign Host headers are
    refused; state-changing methods require a matching loopback Origin
    (CSRF); internal channels use a separate random token; loopback/local
    services bypass proxies.

Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "access"
FILE_NAME = "access.json"
ARCHIVE_DIR = "archive"
TOKEN_FILE = "internal.token"

AUTH_MODES = ("off", "optional", "required")
CAPABILITIES = ("chat", "safe_read", "files", "commands", "desktop", "memory")
GUEST_ALLOWED = ("chat", "safe_read")
MASK = "********"
PBKDF2_ITERS = 100000
MIN_PASSWORD = 8
MAX_PASSWORD = 200
MAX_ARCHIVE = 50

_LOCK = threading.RLock()


class AccessError(RuntimeError):
    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


def _state_dir(repo: Path | None = None,
               state: Path | str | None = None) -> Path:
    if state is not None:
        return Path(state) / DIR_NAME
    from lib import profile_paths as pp
    root = Path(repo) if repo is not None else REPO
    return Path(pp.state_dir(root)) / DIR_NAME


def _private(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    _private(path.parent)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, mode)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _empty() -> dict:
    return {"version": 1, "auth_mode": "off", "require_startup": False,
            "password_hash": "", "password_salt": "",
            "authenticated": False, "auth_at": None,
            "locked": False, "locked_at": None, "lock_reason": "",
            "offline": False, "offline_pending": False,
            "offline_reason": "", "offline_at": None,
            "archived_total": 0,
            "remote_enabled": False, "remote_hash": "",
            "remote_salt": "", "remote_set_at": None}


def _load(root: Path) -> dict:
    path = root / FILE_NAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return _empty()
    if not isinstance(doc, dict):
        return _empty()
    base = _empty()
    base.update(doc)
    if base.get("auth_mode") not in AUTH_MODES:
        base["auth_mode"] = "off"
    return base


def _save(root: Path, doc: dict) -> None:
    _atomic_write(_private(root) / FILE_NAME,
                  json.dumps(doc, ensure_ascii=True, sort_keys=True,
                             indent=1).encode("utf-8"))


def _hash_secret(value: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"),
                               bytes.fromhex(salt_hex),
                               PBKDF2_ITERS).hex()


def _new_salt() -> str:
    return secrets.token_hex(16)


def _check_password(value: str) -> str:
    text = str(value or "")
    if not MIN_PASSWORD <= len(text) <= MAX_PASSWORD:
        raise AccessError(f"password must be {MIN_PASSWORD}..{MAX_PASSWORD} chars",
                          "bad_password_policy")
    return text


# ---------------------------------------------------------- password/auth --

def set_owner_password(password: str, *, state: Path | str | None = None,
                       repo: Path | None = None,
                       now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    text = _check_password(password)
    salt = _new_salt()
    hashed = _hash_secret(text, salt)
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["password_salt"] = salt
        doc["password_hash"] = hashed
        doc["password_set_at"] = now
        _save(root, doc)
    return {"ok": True, "password_set": True, "updated_at": now}


def verify_password(password: str, *, state: Path | str | None = None,
                    repo: Path | None = None) -> bool:
    root = _state_dir(repo, state)
    doc = _load(root)
    want = str(doc.get("password_hash") or "")
    salt = str(doc.get("password_salt") or "")
    if not want or not salt:
        return False
    got = _hash_secret(str(password or ""), salt)
    return hmac.compare_digest(got, want)


def set_auth_mode(mode: str, *, require_startup: bool = False,
                  state: Path | str | None = None,
                  repo: Path | None = None,
                  now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    clean = str(mode or "").strip().lower()
    if clean not in AUTH_MODES:
        raise AccessError("mode must be off, optional or required", "bad_mode")
    if not isinstance(require_startup, bool):
        raise AccessError("require_startup must be a boolean", "bad_flag")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        if clean != "off" and not doc.get("password_hash"):
            raise AccessError("set an owner password first", "password_not_set")
        doc["auth_mode"] = clean
        doc["require_startup"] = require_startup
        doc["mode_updated_at"] = now
        if clean == "off":
            doc["authenticated"] = False
        _save(root, doc)
    return {"ok": True, "mode": clean, "require_startup": require_startup}


def authenticate(password: str, *, state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        if not doc.get("password_hash"):
            raise AccessError("no owner password is set", "password_not_set")
        if not verify_password(password, state=state, repo=repo):
            raise AccessError("wrong password", "bad_password")
        doc["authenticated"] = True
        doc["auth_at"] = now
        _save(root, doc)
    return {"ok": True, "authenticated": True, "mode": doc["auth_mode"],
            "at": now}


def logout(*, state: Path | str | None = None, repo: Path | None = None,
           now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["authenticated"] = False
        doc["logout_at"] = now
        _save(root, doc)
    return {"ok": True, "authenticated": False}


def begin_startup(*, state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    """Apply startup auth policy: required or require_startup clears auth."""
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        prompt = (doc.get("auth_mode") == "required"
                  or bool(doc.get("require_startup")))
        if prompt:
            doc["authenticated"] = False
            _save(root, doc)
    return {"ok": True, "prompt": bool(prompt), "mode": doc.get("auth_mode"),
            "require_startup": bool(doc.get("require_startup"))}


def check_access(capability: str, *, authenticated: bool | None = None,
                 state: Path | str | None = None,
                 repo: Path | None = None) -> dict:
    """Live capability check; reads state every call (immediate effect)."""
    cap = str(capability or "").strip().lower()
    if cap not in CAPABILITIES:
        raise AccessError("unknown capability", "bad_capability")
    root = _state_dir(repo, state)
    doc = _load(root)
    if doc.get("locked"):
        return {"allowed": False, "capability": cap, "guest": False,
                "reason": "locked"}
    if doc.get("offline") and not doc.get("offline_pending"):
        return {"allowed": False, "capability": cap, "guest": False,
                "reason": "offline"}
    mode = doc.get("auth_mode") or "off"
    authed = bool(doc.get("authenticated")) if authenticated is None else bool(
        authenticated)
    if mode == "off":
        return {"allowed": True, "capability": cap, "guest": False,
                "reason": "", "mode": mode}
    allowed = authed or cap in GUEST_ALLOWED
    return {"allowed": allowed, "capability": cap, "guest": not authed,
            "reason": "" if allowed else "guest_limited", "mode": mode,
            "auth_required": True}


def access_matrix(*, state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root)
    rows = {}
    for cap in CAPABILITIES:
        rows[cap] = check_access(cap, state=state, repo=repo)
    return {"ok": True, "mode": doc.get("auth_mode") or "off",
            "authenticated": bool(doc.get("authenticated")),
            "locked": bool(doc.get("locked")),
            "commands": {k: v["allowed"] for k, v in rows.items()}}


# ------------------------------------------------------ session lock/offline

def _archive_conversation(root: Path, conversation, now: float,
                          reason: str) -> dict | None:
    if conversation is None:
        return None
    if isinstance(conversation, list):
        messages = conversation[-500:]
    else:
        messages = [{"content": str(conversation)[:4000]}]
    folder = _private(_private(root) / ARCHIVE_DIR)
    stamp = int(now * 1000)
    target = folder / f"{stamp:013d}.json"
    bump = 0
    while target.exists():
        bump += 1
        target = folder / f"{stamp + bump:013d}.json"
    payload = {"archived_at": now, "reason": str(reason or "")[:120],
               "messages": messages}
    _atomic_write(target, json.dumps(payload, ensure_ascii=True).encode())
    files = sorted(folder.glob("*.json"))
    for old in files[:-MAX_ARCHIVE]:
        try:
            old.unlink()
        except OSError:
            pass
    return {"id": target.stem, "messages": len(messages)}


def lock_session(conversation=None, *, reason: str = "owner",
                 state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        archived = _archive_conversation(root, conversation, now, reason)
        doc["locked"] = True
        doc["locked_at"] = now
        doc["lock_reason"] = str(reason or "")[:120]
        if archived:
            doc["archived_total"] = int(doc.get("archived_total") or 0) + 1
            doc["last_archive"] = archived["id"]
        _save(root, doc)
    return {"ok": True, "locked": True, "archived": archived}


def engage_offline(conversation=None, *, reason: str = "away",
                   state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    """Archive the current conversation and arm offline protection for the
    next turn (offline_pending; applied by next_turn_gate)."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        archived = _archive_conversation(root, conversation, now, reason)
        doc["offline_pending"] = True
        doc["offline_reason"] = str(reason or "")[:120]
        doc["offline_at"] = now
        doc["offline"] = False
        if archived:
            doc["archived_total"] = int(doc.get("archived_total") or 0) + 1
            doc["last_archive"] = archived["id"]
        _save(root, doc)
    return {"ok": True, "offline_pending": True, "applies": "next_turn",
            "archived": archived}


def next_turn_gate(*, state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    """Apply pending offline protection at the next turn boundary."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        applied = False
        if doc.get("offline_pending"):
            doc["offline"] = True
            doc["locked"] = True
            doc["locked_at"] = now
            doc["lock_reason"] = doc.get("offline_reason") or "offline"
            doc["offline_pending"] = False
            doc["offline_applied_at"] = now
            _save(root, doc)
            applied = True
        return {"ok": True, "offline": bool(doc.get("offline")),
                "locked": bool(doc.get("locked")), "applied": applied,
                "reason": doc.get("lock_reason") or ""}


def unlock_session(password: str | None = None, *,
                   state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        if doc.get("password_hash"):
            if not password or not verify_password(password, state=state,
                                                   repo=repo):
                raise AccessError("wrong password", "bad_password")
        elif (doc.get("auth_mode") or "off") != "off":
            raise AccessError("owner password is not set", "password_not_set")
        doc["locked"] = False
        doc["offline"] = False
        doc["offline_pending"] = False
        doc["locked_at"] = None
        doc["lock_reason"] = ""
        if doc.get("password_hash") and password:
            doc["authenticated"] = True
            doc["auth_at"] = now
        _save(root, doc)
    return {"ok": True, "locked": False, "authenticated":
            bool(doc.get("authenticated"))}


def input_allowed(*, state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root)
    allowed = not doc.get("locked") and not (
        doc.get("offline") and not doc.get("offline_pending"))
    reason = ("locked" if doc.get("locked") else
              ("offline" if doc.get("offline") else ""))
    return {"ok": True, "allowed": allowed, "reason": reason}


def conversation_view(conversation, *, state: Path | str | None = None,
                      repo: Path | None = None) -> dict:
    """Hide the conversation while the session is locked."""
    root = _state_dir(repo, state)
    doc = _load(root)
    if doc.get("locked"):
        return {"ok": True, "visible": False, "locked": True,
                "messages": []}
    msgs = list(conversation or [])[:500]
    return {"ok": True, "visible": True, "locked": False, "messages": msgs}


# ---------------------------------------------------- local-only boundary --

def _split_host(host: str) -> tuple[str, int | None]:
    text = str(host or "").strip().lower()
    if not text:
        return "", None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return "", None
        name = text[1:end]
        rest = text[end + 1:]
        if rest.startswith(":") and rest[1:].isdigit():
            return name, int(rest[1:])
        return name, None
    if ":" in text:
        name, port = text.rsplit(":", 1)
        if port.isdigit():
            return name, int(port)
    return text, None


def host_allowed(host: str, *, state: Path | str | None = None,
                 repo: Path | None = None) -> bool:
    name, port = _split_host(host)
    if not name or (port is not None and not 1 <= port <= 65535):
        return False
    if name in ("127.0.0.1", "localhost", "::1"):
        return True
    doc = _load(_state_dir(repo, state))
    return bool(doc.get("remote_enabled"))


def origin_allowed(origin: str | None, host: str) -> bool:
    if origin is None or str(origin).strip() in ("", "null"):
        return False
    host_name, host_port = _split_host(host)
    try:
        parsed = urllib.parse.urlsplit(str(origin))
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    org_name = (parsed.hostname or "").lower()
    try:
        org_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False
    if not host_name:
        return False
    want_port = host_port or (443 if parsed.scheme == "https" else 80)
    return org_name == host_name and org_port == want_port


def enable_remote(passphrase: str, *, state: Path | str | None = None,
                  repo: Path | None = None,
                  now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    text = _check_password(passphrase)
    salt = _new_salt()
    hashed = _hash_secret(text, salt)
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["remote_enabled"] = True
        doc["remote_salt"] = salt
        doc["remote_hash"] = hashed
        doc["remote_set_at"] = now
        _save(root, doc)
    return {"ok": True, "remote_enabled": True, "passphrase_set": True}


def disable_remote(*, state: Path | str | None = None,
                   repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["remote_enabled"] = False
        doc["remote_hash"] = ""
        doc["remote_salt"] = ""
        _save(root, doc)
    return {"ok": True, "remote_enabled": False}


def verify_remote_passphrase(passphrase: str, *, state: Path | str | None = None,
                             repo: Path | None = None) -> bool:
    doc = _load(_state_dir(repo, state))
    want = str(doc.get("remote_hash") or "")
    salt = str(doc.get("remote_salt") or "")
    if not want or not salt:
        return False
    got = _hash_secret(str(passphrase or ""), salt)
    return hmac.compare_digest(got, want)


def check_connection(*, is_loopback: bool = True, host: str = "127.0.0.1:19167",
                     origin: str | None = None, method: str = "GET",
                     passphrase: str | None = None,
                     state: Path | str | None = None,
                     repo: Path | None = None) -> dict:
    """Default local-only connection gate with Host/Origin/CSRF checks."""
    root = _state_dir(repo, state)
    doc = _load(root)
    if not host_allowed(host, state=state, repo=repo):
        return {"allowed": False, "reason": "bad_host"}
    if not is_loopback:
        if not doc.get("remote_enabled"):
            return {"allowed": False, "reason": "remote_disabled"}
        if not doc.get("remote_hash"):
            return {"allowed": False, "reason": "passphrase_required"}
        if not passphrase or not verify_remote_passphrase(
                passphrase, state=state, repo=repo):
            return {"allowed": False, "reason": "remote_unauthorized"}
    verb = str(method or "GET").upper()
    if verb not in ("GET", "HEAD", "OPTIONS"):
        if not origin_allowed(origin, host):
            return {"allowed": False, "reason": "bad_origin"}
    return {"allowed": True, "reason": "",
            "remote": not is_loopback, "loopback_only":
            not bool(doc.get("remote_enabled"))}


def local_service_bypass(url: str) -> bool:
    """Local/private-LAN services bypass system proxies."""
    from mycore.extensions import proxy_bypass
    return proxy_bypass(url)


# ---------------------------------------------------- masks / channel token

def mask_secret(value) -> str:
    """Fixed mask; never reveals length or characters."""
    return MASK if str(value or "") else ""


def secret_field_descriptor() -> dict:
    return {"type": "password", "masked": True, "value": "",
            "autocomplete": "off", "spellcheck": False,
            "never_persist": True}


def internal_token_path(root: Path) -> Path:
    return _private(root) / TOKEN_FILE


def ensure_internal_token(*, rotate: bool = False,
                          state: Path | str | None = None,
                          repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    path = internal_token_path(root)
    with _LOCK:
        if path.is_file() and not rotate:
            token = path.read_text(encoding="utf-8").strip()
            if token:
                return {"ok": True, "rotated": False, "token": token}
        token = secrets.token_urlsafe(32)
        _atomic_write(path, (token + "\n").encode("utf-8"))
    return {"ok": True, "rotated": True, "token": token}


def verify_internal_token(token: str, *, state: Path | str | None = None,
                          repo: Path | None = None) -> bool:
    root = _state_dir(repo, state)
    path = internal_token_path(root)
    try:
        want = path.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return bool(want and token) and hmac.compare_digest(
        str(token), want)


def access_readout(*, state: Path | str | None = None,
                   repo: Path | None = None) -> dict:
    """Secret-free read model of the access state."""
    root = _state_dir(repo, state)
    doc = _load(root)
    token_path = internal_token_path(root)
    return {"ok": True, "auth_mode": doc.get("auth_mode") or "off",
            "require_startup": bool(doc.get("require_startup")),
            "password_set": bool(doc.get("password_hash")),
            "authenticated": bool(doc.get("authenticated")),
            "locked": bool(doc.get("locked")),
            "offline": bool(doc.get("offline")),
            "offline_pending": bool(doc.get("offline_pending")),
            "lock_reason": doc.get("lock_reason") or "",
            "remote_enabled": bool(doc.get("remote_enabled")),
            "remote_passphrase_set": bool(doc.get("remote_hash")),
            "internal_token_set": token_path.is_file(),
            "archived_total": int(doc.get("archived_total") or 0),
            "loopback_only": not bool(doc.get("remote_enabled")),
            "capabilities": access_matrix(state=state, repo=repo)["commands"]}
