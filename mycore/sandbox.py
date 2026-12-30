"""mycore.sandbox — optional execution boundary, secret injection and file gate.

Engineering pieces for a controlled local boundary without new dependencies:

  * policy_config(raw): closed policy shape — mode off|workspace|strict,
    allowed workspace roots, network toggle, max transfer size and overwrite
    approval requirement; defaults keep the shipped behavior (mode off).
  * command_boundary(command, policy): static checks — strict mode refuses
    network tools, paths outside the allowed roots are refused, and literal
    secret shapes are refused before a subprocess is spawned.
  * inject_secrets(required_slots, resolver): minimal injection — only the
    named slots are resolved, a missing slot raises `secret_missing` (never
    a silent empty/plaintext fallback), and values are never returned in
    diagnostics or written to disk.
  * params_digest(params) / verify_approval(approval, params): canonical
    sha256 binding of tool/approval parameters (tampering or changed params
    invalidate the approval).
  * file_transfer_plan/apply_file_transfer: digest + size + root containment
    check, explicit overwrite approval (no silent overwrite) and digest
    re-verification after copy.
  * sandbox_wrapper(argv, policy): optional OS sandbox plan using an existing
    bwrap (Linux) or sandbox-exec (macOS); if the requested sandbox tool is
    missing the plan is refused (`sandbox_unavailable`) instead of silently
    falling back to an unconfined command.

Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import sys
from pathlib import Path

MODES = ("off", "workspace", "strict")
MAX_POLICY_ROOTS = 16
MAX_TRANSFER_BYTES = 50 * 1024 * 1024
SECRET_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_NETWORK_RE = re.compile(
    r"(?i)(?:^|[;&|]\s*)(?:curl|wget|nc|ncat|netcat|ssh|scp|sftp|telnet)\b")
_SECRET_SHAPE_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)")


class SandboxError(RuntimeError):
    def __init__(self, message: str, code: str = "error", detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail


def policy_config(raw=None) -> dict:
    """Validate an optional sandbox policy; defaults are mode off."""
    base = {"mode": "off", "roots": [], "network": True,
            "max_transfer_bytes": MAX_TRANSFER_BYTES,
            "overwrite_approval": True}
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise SandboxError("policy must be an object", "bad_policy")
    out = dict(base)
    if "mode" in raw:
        mode = str(raw.get("mode") or "").strip().lower()
        if mode not in MODES:
            raise SandboxError("mode must be off, workspace or strict",
                               "bad_policy")
        out["mode"] = mode
    if "roots" in raw:
        roots = raw.get("roots")
        if not isinstance(roots, (list, tuple)) or len(roots) > MAX_POLICY_ROOTS:
            raise SandboxError("roots must be a bounded list", "bad_policy")
        clean = []
        for item in roots:
            text = str(item or "").strip()
            if not text:
                raise SandboxError("root must not be empty", "bad_policy")
            clean.append(str(Path(text).expanduser().resolve()))
        out["roots"] = clean
    if "network" in raw:
        if not isinstance(raw["network"], bool):
            raise SandboxError("network must be a boolean", "bad_policy")
        out["network"] = raw["network"]
    if "max_transfer_bytes" in raw:
        value = raw["max_transfer_bytes"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise SandboxError("max_transfer_bytes must be an integer",
                               "bad_policy")
        if not 1 <= value <= MAX_TRANSFER_BYTES:
            raise SandboxError("max_transfer_bytes out of range", "bad_policy")
        out["max_transfer_bytes"] = value
    if "overwrite_approval" in raw:
        if not isinstance(raw["overwrite_approval"], bool):
            raise SandboxError("overwrite_approval must be a boolean",
                               "bad_policy")
        out["overwrite_approval"] = raw["overwrite_approval"]
    return out


def command_boundary(command, policy=None, *, workspace=None) -> dict:
    """Static command checks; returns {allowed, reason, command_len}."""
    if isinstance(command, (list, tuple)):
        text = " ".join(str(x) for x in command)
    else:
        text = str(command or "")
    text = text.strip()
    if not text:
        raise SandboxError("command must not be empty", "bad_command")
    if _SECRET_SHAPE_RE.search(text):
        raise SandboxError("command contains a literal secret shape",
                           "secret_in_command")
    pol = policy_config(policy)
    if pol["mode"] == "off":
        return {"ok": True, "allowed": True, "reason": "",
                "mode": "off", "command_len": len(text)}
    if _NETWORK_RE.search(text) and (not pol["network"] or pol["mode"] == "strict"):
        return {"ok": True, "allowed": False, "reason": "network_blocked",
                "mode": pol["mode"], "command_len": len(text)}
    roots = [Path(r) for r in pol["roots"]]
    if workspace:
        roots.append(Path(workspace).resolve())
    if pol["mode"] == "strict":
        # any absolute path token must live under an allowed root
        for token in re.findall(r"(?:^|\s)(/[^\s'\";|&]+)", text):
            candidate = Path(token).resolve()
            if roots and not any(candidate == r or candidate.is_relative_to(r)
                                 for r in roots):
                return {"ok": True, "allowed": False,
                        "reason": "outside_workspace",
                        "mode": pol["mode"], "command_len": len(text)}
    return {"ok": True, "allowed": True, "reason": "",
            "mode": pol["mode"], "command_len": len(text)}


def inject_secrets(required_slots, resolver, *, env=None) -> dict:
    """Resolve only the requested secret slots; never fall back to plaintext.

    Returns the child environment plus the slot names; resolved values are
    placed only in the environment mapping and never echoed in metadata."""
    if not isinstance(required_slots, (list, tuple)):
        raise SandboxError("required_slots must be a list", "bad_slots")
    if len(required_slots) > 32:
        raise SandboxError("too many secret slots", "bad_slots")
    if not callable(resolver):
        raise SandboxError("resolver must be callable", "bad_slots")
    child = {}
    for key, value in (env or {}).items():
        if not isinstance(key, str) or not SECRET_ENV_RE.match(key):
            raise SandboxError("bad env key", "bad_env")
        child[key] = str(value)
    slots: list[str] = []
    for raw in required_slots:
        slot = str(raw or "").strip()
        if not SECRET_ENV_RE.match(slot):
            raise SandboxError("bad secret slot name", "bad_slots")
        if slot in slots:
            continue
        try:
            value = resolver(slot)
        except Exception:  # noqa: BLE001
            value = None
        if value is None or str(value) == "":
            raise SandboxError(f"secret slot missing: {slot}", "secret_missing")
        child[slot] = str(value)
        slots.append(slot)
    return {"ok": True, "env": child, "slots": slots,
            "injected_count": len(slots)}


def params_digest(params) -> str:
    try:
        canonical = json.dumps(params, ensure_ascii=True, sort_keys=True,
                               separators=(",", ":"))
    except (TypeError, ValueError):
        raise SandboxError("params must be JSON-serializable", "bad_params")
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def make_approval(params, *, approver: str = "owner", now: float = 0.0) -> dict:
    return {"approver": str(approver)[:60], "at": float(now),
            "digest": params_digest(params),
            "scope": "single_use", "used": False}


def verify_approval(approval: dict, params) -> dict:
    """Approval is bound to the exact parameter digest; tamper fails closed."""
    if not isinstance(approval, dict):
        raise SandboxError("approval must be an object", "bad_approval")
    want = str(approval.get("digest") or "")
    got = params_digest(params)
    if not want or len(want) != 64:
        raise SandboxError("approval digest missing", "bad_approval")
    if not hmac.compare_digest(want, got):
        raise SandboxError("approval does not match these parameters",
                           "digest_mismatch")
    if approval.get("used"):
        raise SandboxError("approval already used", "approval_used")
    return {"ok": True, "digest": got,
            "scope": approval.get("scope") or "single_use"}


def _sha256_file(path: Path) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            size += len(block)
            h.update(block)
    return size, h.hexdigest()


def file_transfer_plan(src, dst, *, root, max_bytes=None,
                       overwrite_approved: bool = False) -> dict:
    """Plan a file copy with root, size, digest and overwrite checks."""
    base = Path(root).resolve()
    source = Path(src)
    if not source.is_absolute():
        source = base / source
    target = Path(dst)
    if not target.is_absolute():
        target = base / target
    source = source.resolve()
    target = target.resolve()
    if not source.is_relative_to(base):
        raise SandboxError("source escapes the workspace", "outside_workspace")
    if not target.is_relative_to(base):
        raise SandboxError("target escapes the workspace", "outside_workspace")
    if not source.is_file():
        raise SandboxError("source file not found", "not_found")
    limit = MAX_TRANSFER_BYTES if max_bytes is None else int(max_bytes)
    size, digest = _sha256_file(source)
    if size > limit:
        raise SandboxError("transfer exceeds size limit", "too_large")
    exists = target.exists()
    if exists and target.is_dir():
        raise SandboxError("target is a directory", "bad_target")
    needs_approval = bool(exists and not overwrite_approved)
    return {"ok": True, "src": str(source), "dst": str(target),
            "size": size, "sha256": digest, "exists": exists,
            "needs_approval": needs_approval, "approved": not needs_approval}


def apply_file_transfer(plan: dict, *, expect_digest: str = "",
                        approve: bool = False) -> dict:
    """Execute a planned copy; overwrite needs explicit approval + digest."""
    if not isinstance(plan, dict) or not plan.get("src") or not plan.get("dst"):
        raise SandboxError("bad transfer plan", "bad_plan")
    source = Path(plan["src"])
    target = Path(plan["dst"])
    if not source.is_file():
        raise SandboxError("source file not found", "not_found")
    size, digest = _sha256_file(source)
    if digest != str(plan.get("sha256") or ""):
        raise SandboxError("source changed since the plan", "digest_mismatch")
    if expect_digest and not hmac.compare_digest(digest, str(expect_digest)):
        raise SandboxError("digest is not the approved one", "digest_mismatch")
    if target.exists() and not (approve or plan.get("approved") is True):
        raise SandboxError("overwrite requires explicit approval",
                           "overwrite_requires_approval",
                           detail={"size": size, "sha256": digest})
    data = source.read_bytes()
    if len(data) != size:
        raise SandboxError("source changed during copy", "digest_mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    got_size, got_digest = _sha256_file(target)
    if got_size != size or got_digest != digest:
        raise SandboxError("copied file digest mismatch", "digest_mismatch")
    return {"ok": True, "dst": str(target), "size": size,
            "sha256": digest, "overwritten": bool(plan.get("exists"))}


def sandbox_wrapper(argv, policy=None, *, which=None,
                    platform: str | None = None,
                    workspace=None) -> dict:
    """Optional OS sandbox wrapper; refuses when the requested tool is absent."""
    args = [str(x) for x in (argv or [])]
    if not args:
        raise SandboxError("argv must not be empty", "bad_command")
    pol = policy_config(policy)
    if pol["mode"] == "off":
        return {"ok": True, "wrapped": args, "mechanism": "none",
                "available": True, "reason": ""}
    finder = which if callable(which) else shutil.which
    plat = (platform or sys.platform).lower()
    roots = pol["roots"] or ([str(Path(workspace).resolve())]
                             if workspace else [os.getcwd()])
    if plat.startswith("linux"):
        tool = finder("bwrap")
        if not tool:
            raise SandboxError("bubblewrap (bwrap) is not installed",
                               "sandbox_unavailable")
        wrapped = [str(tool), "--die-with-parent", "--unshare-net" if not pol["network"] else "--share-net"]
        for root in roots:
            wrapped += ["--bind", root, root]
        wrapped += ["--chdir", roots[0], "--"] + args
        return {"ok": True, "wrapped": wrapped, "mechanism": "bwrap",
                "available": True, "reason": ""}
    if plat == "darwin":
        tool = finder("sandbox-exec")
        if not tool:
            raise SandboxError("sandbox-exec is not available",
                               "sandbox_unavailable")
        profile = ("(version 1)(allow default)"
                   + ("" if pol["network"] else "(deny network*)"))
        return {"ok": True, "wrapped": [str(tool), "-p", profile] + args,
                "mechanism": "sandbox-exec", "available": True, "reason": ""}
    raise SandboxError("no sandbox mechanism for this platform",
                       "sandbox_unavailable")
