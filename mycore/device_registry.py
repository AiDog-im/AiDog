"""Unified local device registry + gateway (SSOT Phase C E-DEVICE-1).

Devices carry kind/capabilities/status/risk and last_seen; unknown or
offline devices refuse actions honestly. A gateway runs one action through
prepare -> capability/policy check -> execute (injected driver) -> verify ->
audit, with door-lock automated actions refused by policy. State lives in
state/devices/devices.json (mode 0600) with a bounded audit tail; no secrets.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path

FILE = "devices.json"
KINDS = ("computer", "camera", "home", "printer", "robot", "other")
STATUSES = ("online", "offline", "unknown")
RISKS = ("low", "medium", "high")
MAX_DEVICES = 32
MAX_AUDIT = 100
BLOCKED_ACTIONS = ("unlock_door", "door_unlock", "open_lock", "disable_alarm")
HIGH_RISK_ACTIONS = ("unlock", "door_unlock", "unlock_door", "open_lock",
                     "disable_alarm", "delete_data", "format", "payment", "print")


class DeviceError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _path(state_dir=None) -> Path:
    if state_dir is not None:
        base = Path(state_dir)
    else:
        from lib import profile_paths as pp
        base = pp.state_dir(Path(__file__).resolve().parent.parent)
    return base / "devices" / FILE


def load(state_dir=None) -> dict:
    try:
        doc = json.loads(_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("devices", [])
    doc.setdefault("audit", [])
    doc.setdefault("actions", [])
    ctl = doc.get("control") if isinstance(doc.get("control"), dict) else {}
    doc["control"] = {"peripheral_stopped": bool(ctl.get("peripheral_stopped")),
                      "updated_at": ctl.get("updated_at")}
    return doc


def save(doc: dict, state_dir=None) -> None:
    path = _path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps({
            "devices": doc.get("devices", [])[-MAX_DEVICES:],
            "audit": doc.get("audit", [])[-MAX_AUDIT:],
            "actions": doc.get("actions", [])[-MAX_AUDIT:],
            "control": doc.get("control") or {"peripheral_stopped": False}},
            ensure_ascii=False).encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _clean_list(value, limit=24) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise DeviceError("bad_capabilities")
    out = []
    for item in value:
        s = str(item or "").strip().lower()[:40]
        if not s:
            raise DeviceError("bad_capabilities")
        if s not in out:
            out.append(s)
        if len(out) > limit:
            raise DeviceError("bad_capabilities")
    return out


def add_device(name, kind="other", *, capabilities=None, risk="low",
               status="unknown", address_hint="", state_dir=None,
               now=None) -> dict:
    doc = load(state_dir)
    if len(doc["devices"]) >= MAX_DEVICES:
        raise DeviceError("too_many_devices")
    if kind not in KINDS:
        raise DeviceError("bad_kind")
    if risk not in RISKS:
        raise DeviceError("bad_risk")
    if status not in STATUSES:
        raise DeviceError("bad_status")
    nm = str(name or "").strip()
    if not nm or len(nm) > 60:
        raise DeviceError("bad_name")
    dev = {"id": "dev_" + secrets.token_hex(4), "name": nm, "kind": kind,
           "capabilities": _clean_list(capabilities), "risk": risk,
           "status": status, "address_hint": str(address_hint or "")[:120],
           "last_seen": round(float(now if now is not None else time.time()), 3)}
    doc["devices"].append(dev)
    save(doc, state_dir)
    return {"ok": True, "device": dev}


def update_device(device_id, patch, state_dir=None, now=None) -> dict:
    if not isinstance(patch, dict):
        raise DeviceError("bad_patch")
    allowed = {"name", "kind", "capabilities", "risk", "status",
               "address_hint", "last_seen"}
    if set(patch) - allowed:
        raise DeviceError("unknown_field")
    doc = load(state_dir)
    row = next((d for d in doc["devices"] if d.get("id") == device_id), None)
    if row is None:
        raise DeviceError("unknown_device")
    if "name" in patch:
        nm = str(patch["name"] or "").strip()
        if not nm or len(nm) > 60:
            raise DeviceError("bad_name")
        row["name"] = nm
    if "kind" in patch:
        if patch["kind"] not in KINDS:
            raise DeviceError("bad_kind")
        row["kind"] = patch["kind"]
    if "capabilities" in patch:
        row["capabilities"] = _clean_list(patch["capabilities"])
    if "risk" in patch:
        if patch["risk"] not in RISKS:
            raise DeviceError("bad_risk")
        row["risk"] = patch["risk"]
    if "status" in patch:
        if patch["status"] not in STATUSES:
            raise DeviceError("bad_status")
        row["status"] = patch["status"]
        row["last_seen"] = round(float(now if now is not None else time.time()), 3)
    if "address_hint" in patch:
        row["address_hint"] = str(patch["address_hint"] or "")[:120]
    if "last_seen" in patch:
        row["last_seen"] = float(patch["last_seen"])
    save(doc, state_dir)
    return {"ok": True, "device": row}


def remove_device(device_id, state_dir=None) -> dict:
    doc = load(state_dir)
    if not any(d.get("id") == device_id for d in doc["devices"]):
        raise DeviceError("unknown_device")
    doc["devices"] = [d for d in doc["devices"] if d.get("id") != device_id]
    save(doc, state_dir)
    return {"ok": True, "removed": device_id}


def list_devices(state_dir=None) -> dict:
    doc = load(state_dir)
    return {"ok": True, "devices": doc["devices"]}


def builtin_driver(device: dict):
    """Read-only status drivers for local device kinds (no side effects)."""
    kind = str(device.get("kind") or "")

    def _driver(dev, act, params):
        if act == "status" and kind == "computer":
            from mycore import desktop_input as di
            cap = di.capability()
            return {"ok": True, "evidence": "computer " + str(cap.get("platform")) +
                    " " + str(cap.get("backend")) +
                    " available=" + str(bool(cap.get("available")))}
        if act == "status" and kind == "printer":
            from mycore import printjob as pj
            info = pj.list_printers()
            return {"ok": True, "evidence": "printers=" +
                    str(len(info.get("printers") or [])) +
                    " default=" + str(info.get("default") or "")}
        if act == "print" and kind == "printer":
            from mycore import printjob as pj
            plan, why = pj.prepare(params.get("path"),
                                   params.get("printer") or dev.get("address_hint") or None,
                                   params.get("copies", 1))
            if plan is None:
                return {"ok": False, "error": why or "print_prepare_failed"}
            decided, derr = pj.decide(plan.get("id"), "approve")
            if decided is None:
                return {"ok": False, "error": derr or "print_approve_failed"}
            out, eerr = pj.execute(plan.get("id"))
            if out is None:
                return {"ok": False, "error": eerr or "print_execute_failed"}
            state = str(out.get("state") or out.get("result") or "")
            ok = state in ("ok", "done", "submitted") or bool(out.get("job_id"))
            if not ok:
                return {"ok": False, "error": "print_" + (state or "failed")}
            return {"ok": True, "evidence": "print " + (state or "submitted") +
                    " job=" + str(out.get("job_id") or "")}
        if act == "status" and kind == "home":
            from mycore import home as _home
            model = _home.read_states()
            if model.get("state") == "ok":
                return {"ok": True, "evidence": "home entities=" +
                        str(model.get("count"))}
            return {"ok": False, "error": "home_" +
                    str(model.get("state") or "unknown")[:30]}
        return {"ok": False, "error": "unsupported_action"}

    return _driver


def params_hash(params=None) -> str:
    raw = json.dumps(params if isinstance(params, dict) else {},
                     sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _finish(action_id, device_id, status, started_at, error_code="",
            result_summary="", evidence_items=None, retryable=False,
            **extra) -> dict:
    stamp = round(time.time(), 3)
    out = {"action_id": action_id, "device_id": device_id, "status": status,
           "started_at": started_at, "finished_at": max(started_at, stamp),
           "result_summary": str(result_summary)[:300],
           "evidence": list(evidence_items or []),
           "error_code": error_code, "retryable": bool(retryable),
           "ok": status == "SUCCEEDED",
           "error": error_code, **extra}
    return out


def peripheral_status(state_dir=None) -> dict:
    doc = load(state_dir)
    ctl = doc.get("control") or {}
    return {"ok": True, "stopped": bool(ctl.get("peripheral_stopped")),
            "scope": "peripheral_only", "core_available": True,
            "updated_at": ctl.get("updated_at")}


def _set_peripheral(stopped: bool, state_dir=None, now=None,
                    reason: str = "") -> dict:
    stamp = round(float(now if now is not None else time.time()), 3)
    doc = load(state_dir)
    doc["control"] = {"peripheral_stopped": bool(stopped), "updated_at": stamp}
    row = {"at": stamp, "device_id": "", "action":
           "peripheral_stop" if stopped else "peripheral_start",
           "ok": True, "risk": "low", "evidence": reason[:120],
           "action_id": "ctl_" + secrets.token_hex(4),
           "params_hash": params_hash({"stopped": bool(stopped)})}
    doc["audit"] = (doc.get("audit") or []) + [row]
    save(doc, state_dir)
    return peripheral_status(state_dir)


def stop_peripherals(state_dir=None, now=None) -> dict:
    return _set_peripheral(True, state_dir, now, "peripheral services stopped")


def start_peripherals(state_dir=None, now=None) -> dict:
    return _set_peripheral(False, state_dir, now, "peripheral services started")


def emergency_stop(state_dir=None, now=None) -> dict:
    out = _set_peripheral(True, state_dir, now, "emergency stop")
    out["emergency"] = True
    return out


def gateway_execute(device_id, action, params=None, *, driver=None,
                    approved: bool = False, state_dir=None,
                    now=None, action_id: str | None = None,
                    idempotency_key: str | None = None) -> dict:
    """prepare -> policy -> execute(driver) -> verify evidence -> audit.

    Returns the standard action response shape (action_id, device_id, status,
    started_at, finished_at, result_summary, evidence[], error_code,
    retryable) plus legacy ok/error fields. The optional idempotency_key makes
    a repeated identical request return the stored response without executing
    the driver again; a conflicting request with the same key is REJECTED.
    """
    started_at = round(float(now if now is not None else time.time()), 3)
    act = str(action or "").strip().lower()
    aid = str(action_id or "").strip()[:80] or ("act_" + secrets.token_hex(6))
    phash = params_hash(params)
    ikey = str(idempotency_key or "").strip()[:120]
    doc = load(state_dir)
    if ikey:
        for row in reversed(doc.get("actions") or []):
            if not isinstance(row, dict) or row.get("idempotency_key") != ikey:
                continue
            if (row.get("device_id") == device_id
                    and row.get("action") == act
                    and row.get("params_hash") == phash):
                prior = dict(row.get("response") or {})
                if prior:
                    prior["idempotent_replay"] = True
                    return prior
            conflict = _finish(aid, device_id, "REJECTED", started_at,
                               "idempotency_conflict",
                               "same idempotency key with different request")
            conflict["audit"] = {"at": started_at, "device_id": device_id,
                                 "action": act, "ok": False, "risk": "low",
                                 "evidence": "", "action_id": aid,
                                 "params_hash": phash,
                                 "status": "REJECTED"}
            return conflict
    if act in BLOCKED_ACTIONS:
        raise DeviceError("blocked_door_or_alarm")
    if (doc.get("control") or {}).get("peripheral_stopped"):
        return _finish(aid, device_id, "REJECTED", started_at,
                       "peripheral_stopped",
                       "peripheral services are stopped; core chat/memory remain available")
    dev = next((d for d in doc["devices"] if d.get("id") == device_id), None)
    if dev is None:
        raise DeviceError("unknown_device")
    if dev.get("status") != "online":
        resp = _finish(aid, device_id, "UNKNOWN", started_at,
                       "device_unknown_or_offline",
                       "device status is " + str(dev.get("status") or "unknown"),
                       retryable=True)
        resp["device_status"] = dev.get("status")
        return resp
    cap = act.split("_", 1)[0]
    caps = dev.get("capabilities") or []
    if caps and act not in caps and cap not in caps:
        raise DeviceError("capability_not_supported")
    risk = "high" if act in HIGH_RISK_ACTIONS else dev.get("risk", "low")
    if risk == "high" and not approved:
        return _finish(aid, device_id, "REJECTED", started_at,
                       "approval_required", "approval required for " + act,
                       **{"requires_approval": True, "action": act})
    if not callable(driver):
        driver = (builtin_driver(dev)
                  if (act == "status" or (act == "print" and
                      str(dev.get("kind") or "") == "printer")) else None)
    if not callable(driver):
        return _finish(aid, device_id, "REJECTED", started_at, "no_driver",
                       "no driver for " + act)

    def remember(resp: dict) -> dict:
        stamp = resp.get("finished_at", started_at)
        row = {"at": stamp, "device_id": device_id, "action": act,
               "ok": bool(resp.get("ok")), "risk": risk,
               "action_id": aid, "params_hash": phash,
               "idempotency_key": ikey, "status": resp.get("status"),
               "error_code": resp.get("error_code") or "",
               "evidence": str(resp.get("result_summary") or "")[:120]}
        resp["audit"] = row
        if ikey:
            doc.setdefault("actions", []).append({
                "action_id": aid, "device_id": device_id, "action": act,
                "params_hash": phash, "idempotency_key": ikey,
                "status": resp.get("status"), "response": {
                    k: v for k, v in resp.items() if k != "audit"}})
        doc["audit"] = (doc["audit"] + [row])[-MAX_AUDIT:]
        save(doc, state_dir)
        return resp

    try:
        result = driver(dev, act, params if isinstance(params, dict) else {})
    except TimeoutError:
        resp = _finish(aid, device_id, "UNKNOWN", started_at, "timeout",
                       "driver timed out", retryable=True)
        return remember(resp)
    except Exception as e:  # noqa: BLE001
        resp = _finish(aid, device_id, "UNKNOWN", started_at, "driver_failed",
                       "driver raised " + type(e).__name__, retryable=True,
                       uncertain=True, detail=type(e).__name__)
        return remember(resp)
    ok = isinstance(result, dict) and result.get("ok") is True
    evidence = result.get("evidence") if isinstance(result, dict) else None
    if ok and not evidence:
        resp = _finish(aid, device_id, "UNKNOWN", started_at, "unverified",
                       "driver returned no evidence", retryable=True,
                       uncertain=True)
        return remember(resp)
    if ok:
        ev_text = str(evidence)
        digest = hashlib.sha256(ev_text.encode("utf-8")).hexdigest()[:32]
        resp = _finish(aid, device_id, "SUCCEEDED", started_at, "",
                       ev_text, [{"kind": "driver_evidence",
                                  "digest": digest}],
                       result=result, evidence_text=ev_text)
        return remember(resp)
    err = ""
    if isinstance(result, dict):
        err = str(result.get("error") or "")
    resp = _finish(aid, device_id, "FAILED", started_at, "action_failed",
                   err or "action failed", result=result)
    return remember(resp)


def device_openapi() -> dict:
    """Local contract description for the device gateway (no network)."""
    return {
        "ok": True,
        "openapi": "3.0.3",
        "info": {"title": "AiDog Device Gateway", "version": "1.0.0"},
        "paths": {
            "/api/devices": {
                "get": {"summary": "List devices"},
                "post": {"summary": "Manage devices or execute an action"},
            },
            "/api/devices/{id}/execute": {
                "post": {"summary": "Execute with idempotency_key"},
            },
            "/api/devices/openapi": {
                "get": {"summary": "This contract"},
            },
        },
        "components": {"schemas": {
            "Device": {"type": "object", "required":
                       ["id", "name", "kind", "capabilities", "status", "risk"]},
            "Evidence": {"type": "object",
                         "required": ["kind", "digest"]},
            "ActionResponse": {
                "type": "object",
                "required": ["action_id", "device_id", "status",
                             "started_at", "finished_at", "result_summary",
                             "evidence", "error_code", "retryable"],
                "properties": {
                    "status": {"type": "string",
                               "enum": ["SUCCEEDED", "FAILED", "UNKNOWN",
                                        "REJECTED", "EXPIRED"]},
                    "evidence": {"type": "array", "items":
                                 {"$ref": "#/components/schemas/Evidence"}},
                }},
        }},
    }
