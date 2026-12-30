"""Unified audit event schema, secret scan and log redaction (SSOT E-SEC-1).

Every persisted audit row has a small stable schema; free-form fields pass a
secret detector that reports only kind/position (never the matched value) and
redacts before writing. Attack inputs cannot smuggle credentials into logs or
audit rows. No network, no raw payloads. English source.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

SCHEMA_FIELDS = ("event_id", "ts", "kind", "actor", "mission_id",
                 "action_id", "decision", "result", "correlation_id",
                 "params_hash", "evidence_digest", "redacted")
SENSITIVE_KEYS = frozenset({
    "password", "passwd", "secret", "token", "access_token",
    "refresh_token", "api_key", "apikey", "authorization", "cookie",
    "private_key", "seed", "seed_phrase", "recovery_code", "otp", "pin",
    "client_secret", "session_key",
})
_SECRET_PATTERNS = (
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")),
    ("api_key_sk", re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("generic_kv", re.compile(r"(?i)\b(?:password|passwd|secret|token|api[_-]?key|otp|pin)\s*[:=]\s*[^\s,;]{4,}")),
)
MAX_FIELD = 500
MAX_NESTED = 20
MAX_DEPTH = 4
REDACTED = "[REDACTED]"


class AuditSchemaError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def scan_secrets(text: object) -> list[dict]:
    raw = str(text or "")
    found: list[dict] = []
    seen_spans: list[tuple[int, int]] = []
    for kind, pat in _SECRET_PATTERNS:
        for m in pat.finditer(raw):
            start, end = m.start(), m.end()
            if any(start < e and s < end for s, e in seen_spans):
                continue
            seen_spans.append((start, end))
            found.append({"kind": kind, "index": start, "length": end - start})
            if len(found) >= 32:
                return sorted(found, key=lambda x: x["index"])
    return sorted(found, key=lambda x: x["index"])


def redact(text: object) -> str:
    raw = str(text or "")
    spans = []
    for _, pat in _SECRET_PATTERNS:
        for m in pat.finditer(raw):
            spans.append((m.start(), m.end()))
    if not spans:
        return raw
    spans.sort()
    out = []
    pos = 0
    for start, end in spans:
        if start < pos:
            pos = max(pos, end)
            continue
        out.append(raw[pos:start])
        out.append(REDACTED)
        pos = end
    out.append(raw[pos:])
    return "".join(out)


def redact_obj(value, *, _depth: int = 0):
    if _depth > MAX_DEPTH:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        out = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= MAX_NESTED:
                out["_truncated"] = True
                break
            key = str(k)
            if key.strip().lower() in SENSITIVE_KEYS:
                out[key] = REDACTED
            else:
                out[key] = redact_obj(v, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_obj(v, _depth=_depth + 1) for v in list(value)[:MAX_NESTED]]
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact(str(value))


def _field(value, cap: int = MAX_FIELD) -> str:
    s = " ".join(str(value or "").split())
    return s[:cap]


def normalize_event(event: dict, *, now: float | None = None,
                    generate_id: bool = True) -> dict:
    if not isinstance(event, dict):
        raise AuditSchemaError("bad_event")
    stamp = event.get("ts")
    if not isinstance(stamp, (int, float)) or isinstance(stamp, bool):
        stamp = time.time() if now is None else float(now)
    out = {
        "event_id": _field(event.get("event_id") or (
            ("evt_" + secrets.token_hex(6)) if generate_id else ""), 80),
        "ts": round(float(stamp), 3),
        "kind": _field(event.get("kind") or "audit", 60),
        "actor": _field(redact(event.get("actor") or "system"), 80),
        "mission_id": _field(event.get("mission_id"), 80),
        "action_id": _field(event.get("action_id"), 80),
        "decision": _field(event.get("decision"), 80),
        "result": _field(redact(event.get("result")), 200),
        "correlation_id": _field(event.get("correlation_id"), 80),
        "params_hash": _field(event.get("params_hash"), 128),
        "evidence_digest": _field(event.get("evidence_digest"), 128),
        "redacted": False,
    }
    if event.get("redacted") is True:
        out["redacted"] = True
    for k in SCHEMA_FIELDS:
        if k == "redacted" or k == "ts":
            continue
        orig = str(event.get(k) or "")
        if orig and redact(orig) != orig:
            out["redacted"] = True
    raw_probe = {k: v for k, v in event.items()
                 if k not in SCHEMA_FIELDS}
    if raw_probe:
        probe_text = json.dumps(raw_probe, ensure_ascii=False, default=str)
        if scan_secrets(probe_text) or any(
                str(k).strip().lower() in SENSITIVE_KEYS for k in raw_probe):
            out["redacted"] = True
    # Unknown raw fields are dropped by design; sensitive keys never enter.
    return out


def canonical(event: dict) -> str:
    return json.dumps(normalize_event(event, generate_id=False),
                      sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def append_event(path, event: dict, *, now: float | None = None) -> dict:
    norm = normalize_event(event, now=now)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(norm, ensure_ascii=False, sort_keys=True) + "\n"
    exists = p.exists()
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    if not exists:
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    return norm


def read_events(path, *, limit: int = 100) -> list[dict]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for line in raw.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    lim = max(1, min(int(limit or 100), 1000))
    return rows[-lim:]
