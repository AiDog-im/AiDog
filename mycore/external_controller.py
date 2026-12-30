"""Optional external controller registration (SSOT Phase C E-DUAL-4).

Built-in controllers always work. An external controller is never installed
or downloaded by default: the owner explicitly confirms a local manifest with
source, sha256, license and a loopback-only endpoint; a health check must pass
before registration, failure leaves the built-ins active, and uninstall leaves
no config residue. No AiDog secrets are read or shared.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from pathlib import Path

FILE = "external.json"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,39}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
FORBIDDEN_CAPS = frozenset({"read_secrets", "secrets", "full_disk", "admin",
                            "network_unrestricted"})


class ExternalControllerError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _path(state_dir=None) -> Path:
    if state_dir is not None:
        base = Path(state_dir)
    else:
        from lib import profile_paths as pp
        base = pp.state_dir(Path(__file__).resolve().parent.parent)
    return base / "controllers" / FILE


def _load(state_dir=None) -> dict:
    try:
        doc = json.loads(_path(state_dir).read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("controllers"), dict):
            return doc
    except (OSError, ValueError):
        pass
    return {"controllers": {}}


def _save(doc: dict, state_dir=None) -> None:
    p = _path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    tmp = p.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps({"controllers": doc.get("controllers") or {}},
                                ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def guide() -> dict:
    return {"ok": True, "advanced_only": True, "downloads_by_default": False,
            "builtin_always_available": True, "steps": [
                "Enable only from Advanced settings with an explicit choice.",
                "Provide a local manifest: source, sha256, license and name.",
                "Endpoint must be loopback; token slots are referenced by name only.",
                "Confirm explicitly; a health check must pass before registration.",
                "On health failure or uninstall, built-in controllers remain active with no residue.",
            ], "rejects_secret_access": True}


def validate_manifest(manifest: dict) -> dict:
    if not isinstance(manifest, dict):
        raise ExternalControllerError("bad_manifest")
    cid = str(manifest.get("id") or "").strip()
    if not ID_RE.match(cid):
        raise ExternalControllerError("bad_id")
    name = " ".join(str(manifest.get("name") or "").split())[:80]
    if not name:
        raise ExternalControllerError("bad_name")
    source = str(manifest.get("source") or "").strip()
    if not source or len(source) > 300:
        raise ExternalControllerError("bad_source")
    sha = str(manifest.get("sha256") or "").strip().lower()
    if not SHA_RE.match(sha):
        raise ExternalControllerError("bad_sha256")
    license_text = " ".join(str(manifest.get("license") or "").split())[:80]
    if not license_text:
        raise ExternalControllerError("bad_license")
    endpoint = str(manifest.get("endpoint") or "").strip()
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ExternalControllerError("bad_endpoint")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise ExternalControllerError("loopback_required")
    if parsed.scheme == "http" and host not in ("localhost",) and host not in LOOPBACK_HOSTS:
        raise ExternalControllerError("loopback_required")
    token_slot = str(manifest.get("token_slot") or "").strip()
    if token_slot and (len(token_slot) > 40 or
                       not re.match(r"^[A-Za-z0-9_.-]+$", token_slot)):
        raise ExternalControllerError("bad_token_slot")
    if manifest.get("reads_aidog_secrets") is True:
        raise ExternalControllerError("secret_access_refused")
    caps = manifest.get("capabilities") or []
    if not isinstance(caps, (list, tuple)):
        raise ExternalControllerError("bad_capabilities")
    clean_caps = []
    for c in caps[:12]:
        s = str(c or "").strip().lower()[:40]
        if not s:
            continue
        if s in FORBIDDEN_CAPS:
            raise ExternalControllerError("secret_access_refused")
        if s not in clean_caps:
            clean_caps.append(s)
    return {"id": cid, "name": name, "source": source, "sha256": sha,
            "license": license_text, "endpoint": endpoint,
            "loopback": True, "token_slot": token_slot,
            "capabilities": clean_caps, "reads_aidog_secrets": False}


def list_controllers(state_dir=None) -> dict:
    doc = _load(state_dir)
    rows = [dict(v) for _, v in sorted((doc.get("controllers") or {}).items())
            if isinstance(v, dict)]
    return {"ok": True, "builtin_available": True, "external": rows,
            "active": [r["id"] for r in rows if r.get("status") == "installed"],
            "guide": guide()}


def install(manifest: dict, *, confirm: bool = False, state_dir=None,
            health_fn=None, now: float | None = None) -> dict:
    clean = validate_manifest(manifest)
    if confirm is not True:
        raise ExternalControllerError("explicit_confirmation_required")
    if not callable(health_fn):
        return {"ok": False, "installed": False,
                "error": "health_check_required", "fallback": "builtin"}
    try:
        health = health_fn(dict(clean))
    except Exception as exc:  # noqa: BLE001
        health = {"ok": False, "error": type(exc).__name__}
    if isinstance(health, bool):
        health = {"ok": health, "evidence": ""}
    if not isinstance(health, dict) or health.get("ok") is not True:
        return {"ok": False, "installed": False, "error": "health_check_failed",
                "detail": str((health or {}).get("error") or "")[:80],
                "fallback": "builtin"}
    stamp = round(float(now if now is not None else time.time()), 3)
    row = dict(clean, status="installed", installed_at=stamp,
               health={"ok": True,
                       "evidence": str(health.get("evidence") or "")[:120]})
    doc = _load(state_dir)
    doc.setdefault("controllers", {})[clean["id"]] = row
    _save(doc, state_dir)
    return {"ok": True, "installed": True, "controller": row,
            "fallback": "builtin", "residue": False}


def uninstall(controller_id: str, state_dir=None, *, now: float | None = None) -> dict:
    cid = str(controller_id or "").strip()
    doc = _load(state_dir)
    rows = doc.get("controllers") or {}
    if cid not in rows:
        raise ExternalControllerError("unknown_controller")
    rows.pop(cid, None)
    _save(doc, state_dir)
    return {"ok": True, "removed": cid, "residue": False,
            "fallback": "builtin",
            "at": round(float(now if now is not None else time.time()), 3)}


def status(state_dir=None) -> dict:
    doc = _load(state_dir)
    return {"ok": True, "builtin_available": True,
            "external_installed": len(doc.get("controllers") or {}),
            "active": [k for k, v in (doc.get("controllers") or {}).items()
                       if isinstance(v, dict) and v.get("status") == "installed"]}
