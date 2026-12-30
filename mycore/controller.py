"""Local controlled execution boundary (SSOT Phase C separation of authority).

The agent only proposes intents; a local controller holds the execution
handlers and a per-install token in 0600 state. Requests must present the
token (constant-time compare), a supported controller kind and an observation
binding for side-effecting actions. Results use the standard action envelope
with evidence gating, idempotency and bounded audit; raw parameters/secrets
are never written to audit.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

TOKEN_FILE = "controller_token"
AUDIT_FILE = "controller_audit.json"
KINDS = ("computer", "browser", "terminal", "camera")
SIDE_EFFECT_KINDS = {"act", "click", "type", "key", "drag", "scroll",
                     "submit", "run", "navigate", "open", "snapshot"}
MAX_ACTIONS = 100
MAX_AUDIT = 100


class ControllerError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _base(state_dir=None) -> Path:
    if state_dir is not None:
        return Path(state_dir)
    from lib import profile_paths as pp
    return pp.state_dir(Path(__file__).resolve().parent.parent) / "controller"


def _atomic_write(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def ensure_token(state_dir=None) -> str:
    """Load or create the local controller token; never return it in status."""
    p = _base(state_dir) / TOKEN_FILE
    try:
        tok = p.read_text(encoding="utf-8").strip()
        if len(tok) >= 24:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(32)
    _atomic_write(p, tok)
    return tok


def token_configured(state_dir=None) -> bool:
    try:
        tok = (_base(state_dir) / TOKEN_FILE).read_text(encoding="utf-8").strip()
        return len(tok) >= 24
    except OSError:
        return False


def status(state_dir=None) -> dict:
    return {"ok": True, "token_configured": token_configured(state_dir),
            "kinds": list(KINDS), "local_only": True,
            "secrets_exposed": False}


def params_hash(params=None) -> str:
    raw = json.dumps(params if isinstance(params, dict) else {},
                     sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_ledger(state_dir=None) -> dict:
    p = _base(state_dir) / AUDIT_FILE
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict):
            doc.setdefault("audit", [])
            doc.setdefault("actions", [])
            return doc
    except (OSError, ValueError):
        pass
    return {"audit": [], "actions": []}


def _save_ledger(doc: dict, state_dir=None) -> None:
    _atomic_write(_base(state_dir) / AUDIT_FILE, json.dumps({
        "audit": doc.get("audit", [])[-MAX_AUDIT:],
        "actions": doc.get("actions", [])[-MAX_ACTIONS:]},
        ensure_ascii=False))


def _response(action_id, kind, action, status, started_at, error_code="",
              summary="", evidence=None, retryable=False, **extra) -> dict:
    stamp = round(time.time(), 3)
    return {"action_id": action_id, "controller": kind, "action": action,
            "status": status, "started_at": started_at,
            "finished_at": max(started_at, stamp),
            "result_summary": str(summary)[:300],
            "evidence": list(evidence or []), "error_code": error_code,
            "retryable": bool(retryable), "ok": status == "SUCCEEDED",
            **extra}


def execute(kind: str, action: str, params: dict | None, *,
            token: str | None, handlers: dict, state_dir=None,
            action_id: str | None = None,
            observation_id: str | None = None,
            idempotency_key: str | None = None,
            now: float | None = None) -> dict:
    started_at = round(float(now if now is not None else time.time()), 3)
    k = str(kind or "").strip().lower()
    act = str(action or "").strip().lower()
    aid = str(action_id or "").strip()[:80] or ("ctl_" + secrets.token_hex(6))
    phash = params_hash(params)
    expected = ensure_token(state_dir)
    if not isinstance(token, str) or not hmac.compare_digest(token, expected):
        return _response(aid, k, act, "REJECTED", started_at, "unauthorized",
                         "controller token required")
    if k not in KINDS:
        return _response(aid, k, act, "REJECTED", started_at,
                         "unsupported_controller", "unknown controller kind")
    if not isinstance(handlers, dict) or not callable(handlers.get(k)):
        return _response(aid, k, act, "REJECTED", started_at,
                         "no_controller", "controller handler not installed")
    if act in SIDE_EFFECT_KINDS and not str(observation_id or "").strip():
        return _response(aid, k, act, "REJECTED", started_at,
                         "observation_required",
                         "side-effecting action needs an observation binding")
    ikey = str(idempotency_key or "").strip()[:120]
    ledger = _load_ledger(state_dir)
    if ikey:
        for row in reversed(ledger.get("actions") or []):
            if not isinstance(row, dict) or row.get("idempotency_key") != ikey:
                continue
            if (row.get("controller") == k and row.get("action") == act
                    and row.get("params_hash") == phash):
                prior = dict(row.get("response") or {})
                if prior:
                    prior["idempotent_replay"] = True
                    return prior
            return _response(aid, k, act, "REJECTED", started_at,
                             "idempotency_conflict",
                             "same idempotency key with different request")
    try:
        result = handlers[k](act, dict(params) if isinstance(params, dict)
                             else {}, {"observation_id": observation_id,
                                       "action_id": aid})
    except TimeoutError:
        return _remember(ledger, state_dir, _response(
            aid, k, act, "UNKNOWN", started_at, "timeout",
            "controller handler timed out", retryable=True), phash, ikey)
    except Exception as exc:  # noqa: BLE001
        return _remember(ledger, state_dir, _response(
            aid, k, act, "UNKNOWN", started_at, "handler_failed",
            "controller handler raised " + type(exc).__name__,
            retryable=True), phash, ikey)
    ok = isinstance(result, dict) and result.get("ok") is True
    evidence = result.get("evidence") if isinstance(result, dict) else None
    if ok and not evidence:
        return _remember(ledger, state_dir, _response(
            aid, k, act, "UNKNOWN", started_at, "unverified",
            "handler returned no evidence", retryable=True), phash, ikey)
    if ok:
        ev_text = str(evidence)
        digest = hashlib.sha256(ev_text.encode("utf-8")).hexdigest()[:32]
        return _remember(ledger, state_dir, _response(
            aid, k, act, "SUCCEEDED", started_at, "", ev_text,
            [{"kind": "controller_evidence", "digest": digest}],
            result=result), phash, ikey)
    err = str(result.get("error") or "") if isinstance(result, dict) else ""
    return _remember(ledger, state_dir, _response(
        aid, k, act, "FAILED", started_at, "action_failed",
        err or "controller action failed", result=result), phash, ikey)


def _remember(ledger: dict, state_dir, resp: dict, phash: str,
              ikey: str) -> dict:
    stamp = resp.get("finished_at")
    row = {"at": stamp, "controller": resp.get("controller"),
           "action": resp.get("action"), "action_id": resp.get("action_id"),
           "params_hash": phash, "status": resp.get("status"),
           "ok": bool(resp.get("ok")),
           "error_code": resp.get("error_code") or "",
           "evidence_digest": ((resp.get("evidence") or [{}])[0] or {}).get(
               "digest", "")}
    resp["audit"] = row
    ledger["audit"] = (ledger.get("audit") or []) + [row]
    if ikey:
        ledger["actions"] = (ledger.get("actions") or []) + [{
            "action_id": resp.get("action_id"),
            "controller": resp.get("controller"),
            "action": resp.get("action"), "params_hash": phash,
            "idempotency_key": ikey, "response": {
                k: v for k, v in resp.items() if k != "audit"}}]
    _save_ledger(ledger, state_dir)
    return resp
