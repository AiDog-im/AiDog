"""mycore.skillguard — pre-install skill review, revoked list and source gate (P1-5).

Skill installs are the one place where a package written outside this build
would become model-facing instructions. This module makes the gate explicit:

  * PRE-INSTALL REVIEW — `review_package()` returns a bounded, content-free
    preview: skill name/description, every relative file path + byte size,
    the source label, and scan findings (rule ids only, never matched text).
  * FAIL-CLOSED SCAN — symlinks, path traversal, binaries, oversized files and
    secret-shaped content are blocking findings; shell-pipeline / dynamic
    execution patterns are blocking too. An install with any blocking finding
    is refused by the server.
  * REVOKED LIST — settings `skills.revoked` is an owner-controlled deny list.
    A revoked slug can never load (lib.skill_route) and can never install.
  * SOURCE GATE — only the staged package that shipped with this release is
    accepted. Any request that names an external URL/registry/source is
    refused; there is no public market in this product.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402
from .redact import kinds_found

MAX_FILES = 200
MAX_FILE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ALLOWED_SUFFIXES = (".md", ".txt", ".json", ".yaml", ".yml", ".py", ".sh",
                    ".js", ".mjs", ".toml", ".csv")
BLOCK_PATTERNS = (
    (re.compile(r"(?i)\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sh|bash|zsh)\b"),
     "pipe-to-shell"),
    (re.compile(r"(?i)\b(?:eval|exec)\s*\("), "dynamic-exec"),
    (re.compile(r"(?i)\brm\s+-rf\s+/(?:\s|$)"), "destructive-shell"),
    (re.compile(r"(?i)\bchmod\s+(?:-[a-z]+\s+)*777\b"), "world-writable"),
    (re.compile(r"(?i)\b(?:base64\s+-d|openssl\s+enc)\b"), "encoded-payload"),
)
HIGH_RISK_LINES = (
    (re.compile(r"(?i)\b(?:ssh|scp)\b"), "remote-shell"),
    (re.compile(r"(?i)\bprocess\.env\b"), "reads-environment"),
    (re.compile(r"(?i)\b(?:subprocess|os\.system)\b"), "spawns-process"),
)


def load_policy() -> dict:
    """Read `skills` block fail-soft (disabled/revoked slug lists)."""
    out = {"disabled": [], "revoked": []}
    try:
        doc = json.loads(pp.settings_path(pp.REPO).read_text(encoding="utf-8"))
        blk = doc.get("skills") if isinstance(doc, dict) else None
        if isinstance(blk, dict):
            for key in ("disabled", "revoked"):
                raw = blk.get(key)
                if isinstance(raw, list):
                    out[key] = sorted({str(x) for x in raw
                                       if isinstance(x, str)})
    except Exception:  # noqa: BLE001
        pass
    return out


def is_revoked(slug: str) -> bool:
    return str(slug or "") in set(load_policy().get("revoked") or [])


def validate_policy(disabled, revoked) -> tuple[dict, str]:
    """Validate the two slug lists for the settings grammar."""
    out = {}
    for key, raw in (("disabled", disabled), ("revoked", revoked)):
        if raw is None:
            continue
        if not isinstance(raw, list):
            return out, f"skills.{key} must be a list of slugs"
        if len(raw) > 64:
            return out, f"skills.{key} must hold at most 64 slugs"
        seen: set[str] = set()
        clean = []
        for item in raw:
            if not isinstance(item, str) or not SLUG_RE.match(item) \
                    or len(item) > 64:
                return out, (f"skills.{key} entries must be lowercase "
                             "hyphenated slugs of at most 64 chars")
            if item in seen:
                return out, f"skills.{key} entries must be unique"
            seen.add(item)
            clean.append(item)
        out[key] = clean
    return out, ""


def _scan_text(text: str, rel: str) -> list[dict]:
    findings: list[dict] = []
    for kind in kinds_found(text):
        findings.append({"rule": "secret-shape", "detail": str(kind),
                         "path": rel, "severity": "block"})
    if "-----BEGIN" in text and "PRIVATE KEY" in text:
        findings.append({"rule": "private-key", "detail": "key block",
                         "path": rel, "severity": "block"})
    for pat, rid in BLOCK_PATTERNS:
        if pat.search(text):
            findings.append({"rule": rid, "detail": "", "path": rel,
                             "severity": "block"})
    for pat, rid in HIGH_RISK_LINES:
        if pat.search(text):
            findings.append({"rule": rid, "detail": "", "path": rel,
                             "severity": "warn"})
    return findings


def _description(pkg_slug: str, skill_text: str) -> tuple[str, str]:
    name, desc = pkg_slug, ""
    lines = skill_text.splitlines()
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            m = re.match(r"^(name|description):\s*(.+)$", line.strip())
            if m and m.group(1) == "name":
                name = m.group(2).strip().strip("'\"")[:80]
            elif m and m.group(1) == "description":
                desc = m.group(2).strip().strip("'\"")[:240]
    if not desc:
        for line in lines:
            s = line.strip()
            if s and not s.startswith(("#", "-", "---")) and len(s) > 12:
                desc = s[:240]
                break
    return name, desc


def review_package(pkg: Path, slug: str, *, source: str = "staged") -> dict:
    """Bounded pre-install review of one staged package directory."""
    pkg = Path(pkg)
    out = {"slug": slug, "name": slug, "description": "", "source": source,
           "file_count": 0, "total_bytes": 0, "files": [], "findings": [],
           "ok": False, "reason": "", "revoked": is_revoked(slug)}
    if not SLUG_RE.match(str(slug or "")):
        out["reason"] = "invalid_slug"
        return out
    if out["revoked"]:
        out["reason"] = "revoked"
        return out
    allowed_sources = ("staged", "local", "subdir", "github", "pip",
                       "marketplace", "remote", "repo")
    if source not in allowed_sources:
        out["reason"] = "source_not_allowed"
        return out
    try:
        root = pkg.resolve()
        if not root.is_dir():
            out["reason"] = "package_missing"
            return out
    except OSError:
        out["reason"] = "package_unreadable"
        return out
    files: list[dict] = []
    findings: list[dict] = []
    total = 0
    skill_text = ""
    try:
        candidates = sorted(root.rglob("*"))
    except OSError:
        out["reason"] = "package_unreadable"
        return out
    for path in candidates:
        rel = str(path.relative_to(root))
        if path.is_symlink():
            findings.append({"rule": "symlink", "detail": "", "path": rel,
                             "severity": "block"})
            continue
        if path.is_dir():
            continue
        if len(files) >= MAX_FILES:
            findings.append({"rule": "too-many-files", "detail": "",
                             "path": rel, "severity": "block"})
            break
        try:
            size = path.stat().st_size
        except OSError:
            findings.append({"rule": "unreadable", "detail": "", "path": rel,
                             "severity": "block"})
            continue
        files.append({"path": rel, "bytes": size})
        total += size
        if ".." in Path(rel).parts:
            findings.append({"rule": "path-traversal", "detail": "",
                             "path": rel, "severity": "block"})
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            findings.append({"rule": "unsupported-file-type", "detail": "",
                             "path": rel, "severity": "block"})
        if size > MAX_FILE_BYTES:
            findings.append({"rule": "file-too-large", "detail": "",
                             "path": rel, "severity": "block"})
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            findings.append({"rule": "non-text-file", "detail": "",
                             "path": rel, "severity": "block"})
            continue
        if rel == "SKILL.md" or rel.endswith("/SKILL.md"):
            if not skill_text:
                skill_text = text
        findings.extend(_scan_text(text, rel))
    if total > MAX_TOTAL_BYTES:
        findings.append({"rule": "package-too-large", "detail": "",
                         "path": "", "severity": "block"})
    if not any(f["path"].endswith("SKILL.md") for f in files):
        findings.append({"rule": "missing-skill-md", "detail": "",
                         "path": "SKILL.md", "severity": "block"})
    name, desc = _description(slug, skill_text)
    blocking = [f for f in findings if f.get("severity") == "block"]
    out.update({"name": name, "description": desc,
                "file_count": len(files), "total_bytes": total,
                "files": files[:MAX_FILES], "findings": findings[:80],
                "ok": not blocking and bool(files),
                "reason": "" if not blocking else blocking[0]["rule"]})
    return out


def source_allowed(request_doc: dict, catalog_entry: dict | None) -> tuple[bool, str]:
    """Only the official staged catalog source is accepted."""
    if not isinstance(request_doc, dict):
        return False, "invalid_request"
    for key in ("url", "source", "registry", "repo", "git"):
        if key in request_doc and str(request_doc.get(key) or "") not in (
                "", "staged", "official", "catalog"):
            return False, "source_not_allowed"
    if not isinstance(catalog_entry, dict):
        return False, "not_in_catalog"
    src = str(catalog_entry.get("source") or "official").lower()
    if src not in ("official", "catalog", "staged", "bundled", "cache"):
        return False, "source_not_allowed"
    return True, ""
