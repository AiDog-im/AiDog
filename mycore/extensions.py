"""mycore.extensions — MCP on-demand lifecycle and multi-source skill lifecycle.

Two local stores under ``<state>/extensions/`` (0600 files, 0700 folders):

  mcp.json     MCP server registrations: connect states, failure reasons,
               tool counts, connect/use times and first-use confirmation.
               Nothing connects at startup: a server stays grey (off) until
               the owner confirms the preview and calls connect_on_demand.
               The indicator is green (connected/in use), grey (off) or
               yellow (last attempt failed with an honest reason).
               Loopback/private-LAN URLs are marked proxy_bypass.
  skills.json  Installed skills registry plus installed/ and backups/ trees.
               Multi-source install (local, subdir, staged, github, pip,
               marketplace, remote, repo) goes through skillguard review;
               a falsified source is refused; replacing an existing skill
               backs up the old tree first; uninstall removes the exact
               installed tree and backups; program skills require a first
               launch confirmation; must/must_not constraints are hard
               denials and can never grant tool permissions.

Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "extensions"
MCP_FILE = "mcp.json"
SKILLS_FILE = "skills.json"
INSTALLED = "installed"
BACKUPS = "backups"

SKILL_SOURCES = ("local", "subdir", "staged", "github", "pip",
                 "marketplace", "remote", "repo")
SKILL_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MCP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
SLOT_REF_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)$")
MAX_MCP = 16
MAX_SKILLS = 100
MAX_TEXT = 2000

_LOCK = threading.RLock()


class ExtError(RuntimeError):
    """An extension lifecycle operation failed. ``detail`` is optional."""

    def __init__(self, message: str, code: str = "error", detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail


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


def _load(root: Path, name: str, key: str) -> dict:
    path = root / name
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {key: {}}
    if not isinstance(doc, dict) or not isinstance(doc.get(key), dict):
        return {key: {}}
    return doc


def _save(root: Path, name: str, doc: dict) -> None:
    _atomic_write(_private(root) / name,
                  json.dumps(doc, ensure_ascii=True, sort_keys=True,
                             indent=1).encode("utf-8"))


# ------------------------------------------------------------ proxy seam ---

def _host_of(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
        host = parsed.hostname or ""
    except ValueError:
        return ""
    return str(host).strip().lower()


def proxy_bypass(url: str) -> bool:
    """True when the target is local or private-LAN (bypass system proxy)."""
    host = _host_of(url)
    if not host:
        return False
    if host in ("localhost", "localhost.localdomain") or host.endswith(
            (".local", ".lan", ".internal", ".home.arpa")):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return bool(ip.is_loopback or ip.is_private or ip.is_link_local)
    except ValueError:
        return False


# ------------------------------------------------------------------ MCP ----

def _mcp_entries(root: Path) -> dict:
    return _load(root, MCP_FILE, "servers")


def _mcp_public(entry: dict) -> dict:
    state = entry.get("state") or "off"
    indicator = "yellow" if state == "failed" else (
        "green" if state == "connected" else "grey")
    return {
        "name": entry.get("name"),
        "transport": entry.get("transport"),
        "state": state,
        "indicator": indicator,
        "in_use": bool(entry.get("in_use")),
        "tool_count": int(entry.get("tool_count") or 0),
        "tools": list(entry.get("tools") or [])[:64],
        "connected_at": entry.get("connected_at"),
        "last_used_at": entry.get("last_used_at"),
        "last_error": str(entry.get("last_error") or ""),
        "confirmed": bool(entry.get("confirmed")),
        "proxy_bypass": bool(entry.get("proxy_bypass")),
        "target": entry.get("url") if entry.get("transport") == "http" else (
            entry.get("command") or ""),
    }


def _slot_names(block) -> list[str]:
    names: list[str] = []
    if not isinstance(block, dict):
        return names
    for _key, value in block.items():
        match = SLOT_REF_RE.fullmatch(str(value or ""))
        if not match:
            raise ExtError("env/headers must reference $SLOT names only",
                           "raw_secret_refused")
        if match.group(1) not in names:
            names.append(match.group(1))
    return names


def register_mcp(name: str, config: dict, *, state: Path | str | None = None,
                 repo: Path | None = None, now: float | None = None) -> dict:
    """Register a server without connecting it (state starts grey/off)."""
    now = float(now if now is not None else time.time())
    clean = str(name or "").strip()
    if not MCP_NAME_RE.match(clean):
        raise ExtError("name must be 1..32 word chars", "bad_name")
    if not isinstance(config, dict):
        raise ExtError("config must be an object", "bad_config")
    transport = str(config.get("transport") or "").strip().lower()
    if transport not in ("stdio", "http"):
        raise ExtError("transport must be stdio or http", "bad_config")
    command = str(config.get("command") or "").strip()
    url = str(config.get("url") or "").strip()
    if transport == "stdio":
        if not command or len(command) > 512:
            raise ExtError("stdio requires a command (max 512)", "bad_config")
        if not isinstance(config.get("env", {}), dict):
            raise ExtError("env must be an object", "bad_config")
        env_slots = _slot_names(config.get("env"))
        headers_slots: list[str] = []
        bypass = True
    else:
        if not url or len(url) > 512 or not url.startswith(("http://", "https://")):
            raise ExtError("http requires an http(s) url", "bad_config")
        if not isinstance(config.get("headers", {}), dict):
            raise ExtError("headers must be an object", "bad_config")
        headers_slots = _slot_names(config.get("headers"))
        env_slots = []
        bypass = proxy_bypass(url)
    tools_allow = [str(x)[:60] for x in (config.get("tools") or [])][:16]
    deny = [str(x)[:60] for x in (config.get("deny") or [])][:16]
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _mcp_entries(root)
        if clean not in doc["servers"] and len(doc["servers"]) >= MAX_MCP:
            raise ExtError("too many registered servers", "too_many")
        entry = {
            "name": clean, "transport": transport,
            "command": command if transport == "stdio" else "",
            "url": url if transport == "http" else "",
            "env_slots": env_slots, "header_slots": headers_slots,
            "tools_allow": tools_allow, "deny": deny,
            "proxy_bypass": bypass,
            "state": "off", "in_use": False, "tool_count": 0,
            "tools": [], "connected_at": None, "last_used_at": None,
            "last_error": "", "confirmed": False, "created": now,
        }
        doc["servers"][clean] = entry
        _save(root, MCP_FILE, doc)
    return {"ok": True, "server": _mcp_public(entry)}


def unregister_mcp(name: str, *, state: Path | str | None = None,
                   repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _mcp_entries(root)
        if name not in doc["servers"]:
            raise ExtError("server not registered", "not_found")
        doc["servers"].pop(name)
        _save(root, MCP_FILE, doc)
    return {"ok": True, "removed": name}


def mcp_status(*, state: Path | str | None = None,
               repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _mcp_entries(root)
    rows = [_mcp_public(e) for e in doc["servers"].values()]
    rows.sort(key=lambda r: str(r.get("name")))
    in_use = [r for r in rows if r.get("state") == "connected"
              and r.get("in_use")]
    counts = {"green": sum(1 for r in rows if r["indicator"] == "green"),
              "grey": sum(1 for r in rows if r["indicator"] == "grey"),
              "yellow": sum(1 for r in rows if r["indicator"] == "yellow")}
    badge = None
    if in_use:
        badge = {"in_use": True,
                 "servers": [r["name"] for r in in_use],
                 "tool_count": sum(r["tool_count"] for r in in_use),
                 "connected_at": min(float(r.get("connected_at") or 0)
                                     for r in in_use)}
    return {"ok": True, "servers": rows, "counts": counts,
            "active_badge": badge}


def first_use_preview(name: str, *, state: Path | str | None = None,
                      repo: Path | None = None) -> dict:
    """What would run/connect before first use: argv or URL, env SLOT names,
    allow/deny filters and proxy bypass — never a secret value."""
    root = _state_dir(repo, state)
    entry = _mcp_entries(root)["servers"].get(str(name or ""))
    if not isinstance(entry, dict):
        raise ExtError("server not registered", "not_found")
    what = (f"run {entry.get('command')}" if entry.get("transport") == "stdio"
            else f"connect {entry.get('url')}")
    return {"ok": True, "preview": {
        "name": entry["name"], "transport": entry["transport"],
        "what": what, "command": entry.get("command", ""),
        "url": entry.get("url", ""),
        "env_slots": list(entry.get("env_slots") or []),
        "header_slots": list(entry.get("header_slots") or []),
        "tools_allow": list(entry.get("tools_allow") or []),
        "deny": list(entry.get("deny") or []),
        "proxy_bypass": bool(entry.get("proxy_bypass")),
        "confirmation_required": not entry.get("confirmed"),
    }}


def confirm_first_use(name: str, approved: bool, *,
                      state: Path | str | None = None,
                      repo: Path | None = None,
                      now: float | None = None) -> dict:
    if not isinstance(approved, bool):
        raise ExtError("approved must be a boolean", "bad_flag")
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _mcp_entries(root)
        entry = doc["servers"].get(str(name or ""))
        if not isinstance(entry, dict):
            raise ExtError("server not registered", "not_found")
        entry["confirmed"] = approved
        entry["confirmed_at"] = now
        if not approved:
            entry["state"] = "off"
            entry["in_use"] = False
        _save(root, MCP_FILE, doc)
    return {"ok": True, "server": _mcp_public(entry)}


def connect_on_demand(name: str, connector=None, *, now: float | None = None,
                      state: Path | str | None = None,
                      repo: Path | None = None) -> dict:
    """Connect a registered server after confirmation (never at startup).

    ``connector(entry, preview)`` returns a list of tool names or
    ``{"ok": bool, "tools": [...], "reason": str}``. Failures set the yellow
    state with a bounded reason; no secret values are stored or echoed."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _mcp_entries(root)
        entry = doc["servers"].get(str(name or ""))
        if not isinstance(entry, dict):
            raise ExtError("server not registered", "not_found")
        if entry.get("state") == "connected":
            return {"ok": True, "already": True,
                    "server": _mcp_public(entry)}
        if not entry.get("confirmed"):
            raise ExtError("first use requires confirmation",
                           "needs_confirmation")
        preview = first_use_preview(name, state=state, repo=repo)["preview"]
        call_cfg = {k: entry.get(k) for k in
                    ("name", "transport", "command", "url", "env_slots",
                     "header_slots", "tools_allow", "deny", "proxy_bypass")}
        try:
            if callable(connector):
                result = connector(call_cfg, preview)
            else:
                result = {"ok": False, "reason": "connector_unavailable"}
            if isinstance(result, dict):
                ok = result.get("ok", True) is not False
                tools = result.get("tools") or []
                reason = str(result.get("reason") or "")
            else:
                ok = True
                tools = result or []
                reason = ""
            names = []
            for item in list(tools)[:64]:
                token = item.get("name") if isinstance(item, dict) else item
                if isinstance(token, str) and token.strip():
                    names.append(token.strip()[:80])
            if not ok:
                raise ExtError(reason[:200] or "connect failed", "connect_failed")
            entry["state"] = "connected"
            entry["connected_at"] = now
            entry["last_error"] = ""
            entry["tool_count"] = len(names)
            entry["tools"] = names
            entry["in_use"] = False
        except Exception as exc:  # noqa: BLE001 — failure is stored honestly
            reason_text = (str(exc) if isinstance(exc, ExtError)
                           else type(exc).__name__)
            entry["state"] = "failed"
            entry["last_error"] = (reason_text or "connect failed")[:200]
            entry["tool_count"] = 0
            entry["tools"] = []
            entry["in_use"] = False
            doc["servers"][name] = entry
            _save(root, MCP_FILE, doc)
            return {"ok": False, "code": "connect_failed",
                    "server": _mcp_public(entry)}
        doc["servers"][name] = entry
        _save(root, MCP_FILE, doc)
    return {"ok": True, "already": False, "server": _mcp_public(entry)}


def use_mcp(name: str, *, tool: str = "", now: float | None = None,
            state: Path | str | None = None,
            repo: Path | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _mcp_entries(root)
        entry = doc["servers"].get(str(name or ""))
        if not isinstance(entry, dict):
            raise ExtError("server not registered", "not_found")
        if entry.get("state") != "connected":
            raise ExtError("server is not connected", "not_connected")
        entry["in_use"] = True
        entry["last_used_at"] = now
        if tool:
            entry["last_tool"] = str(tool)[:80]
        doc["servers"][name] = entry
        _save(root, MCP_FILE, doc)
    return {"ok": True, "server": _mcp_public(entry)}


def disconnect_mcp(name: str, *, state: Path | str | None = None,
                   repo: Path | None = None,
                   now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _mcp_entries(root)
        entry = doc["servers"].get(str(name or ""))
        if not isinstance(entry, dict):
            raise ExtError("server not registered", "not_found")
        entry["state"] = "off"
        entry["in_use"] = False
        entry["tool_count"] = 0
        entry["tools"] = []
        entry["disconnected_at"] = now
        doc["servers"][name] = entry
        _save(root, MCP_FILE, doc)
    return {"ok": True, "server": _mcp_public(entry)}


# --------------------------------------------------------------- skills ----

def parse_source(source) -> dict:
    """Normalize a skill source descriptor; unknown forms are refused."""
    if isinstance(source, dict):
        typ = str(source.get("type") or "").strip().lower()
        if typ not in SKILL_SOURCES:
            raise ExtError("unknown skill source", "bad_source")
        out = {"type": typ}
        for key in ("path", "sub", "ref", "name", "url", "package", "slug"):
            if source.get(key) is not None:
                out[key] = str(source[key]).strip()
        if typ in ("local", "subdir") and not out.get("path"):
            raise ExtError("local source requires a path", "bad_source")
        if typ == "github" and not out.get("ref") and not out.get("name"):
            raise ExtError("github source requires owner/repo", "bad_source")
        if typ in ("pip", "marketplace", "remote", "repo") and not (
                out.get("name") or out.get("package") or out.get("url")
                or out.get("slug")):
            raise ExtError("source requires a target", "bad_source")
        return out
    text = str(source or "").strip()
    if not text:
        raise ExtError("source is required", "bad_source")
    if ":" in text:
        prefix, rest = text.split(":", 1)
        typ = prefix.strip().lower()
        rest = rest.strip()
        if typ in SKILL_SOURCES and rest:
            if typ == "subdir" and "#" in rest:
                path, sub = rest.split("#", 1)
                return {"type": "subdir", "path": path, "sub": sub}
            key = {"local": "path", "subdir": "path", "github": "ref",
                   "pip": "package", "marketplace": "slug",
                   "remote": "url", "repo": "name", "staged": "slug"}[typ]
            return {"type": typ, key: rest}
    raise ExtError("unknown skill source", "bad_source")


def _tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(path.read_bytes())
    return h.hexdigest()


def _count_files(root: Path) -> int:
    return sum(1 for p in root.rglob("*") if p.is_file())


def _secure_tree(root: Path) -> None:
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    for path in root.rglob("*"):
        try:
            if path.is_dir():
                os.chmod(path, 0o700)
            elif path.is_file():
                os.chmod(path, 0o600)
        except OSError:
            pass


def _frontmatter(text: str) -> dict:
    lines = str(text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict = {}
    key = ""
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.strip().startswith("- ") and key:
            out.setdefault(key, []).append(line.strip()[2:].strip())
        elif ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower()
            val = v.strip()
            if val:
                out[key] = val
            elif key not in out:
                out[key] = []
    return out


def _skill_meta(pkg: Path) -> dict:
    md = pkg / "SKILL.md"
    try:
        text = md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    fm = _frontmatter(text)
    must = fm.get("must") if isinstance(fm.get("must"), list) else []
    must_not = fm.get("must_not") if isinstance(fm.get("must_not"), list) else []
    if isinstance(fm.get("forbid"), list):
        must_not = must_not + fm["forbid"]
    program = str(fm.get("program") or "").strip().lower() in (
        "true", "yes", "1") or any(
        p.suffix.lower() in (".py", ".sh", ".js", ".mjs")
        for p in pkg.rglob("*") if p.is_file())
    return {"constraints": {"must": [str(x)[:80] for x in must[:20]],
                            "must_not": [str(x)[:80] for x in must_not[:20]]},
            "program": program, "frontmatter": fm}


def _dep_plan(pkg: Path) -> dict:
    required: list[str] = []
    optional: list[str] = []
    for name, target in (("requirements.txt", required),
                         ("requirements-optional.txt", optional)):
        try:
            lines = (pkg / name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            item = line.strip()
            if not item or item.startswith("#"):
                continue
            if len(item) <= 120 and item not in target:
                target.append(item)
    return {"required": required[:50], "optional": optional[:50],
            "optional_needs_user_decision": True}


def _materialize_files(files: dict) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="aidog-skill-"))
    for rel, content in list(files.items())[:200]:
        rel_path = Path(str(rel).replace("\\", "/"))
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise ExtError("refused file path in fetched skill", "bad_source")
        target = folder / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")
    return folder


def _resolve_source_dir(slug: str, spec: dict, *, repo: Path | None,
                        fetcher=None) -> tuple[Path, Path | None]:
    typ = spec["type"]
    if typ == "local":
        path = Path(spec.get("path") or "")
        if not path.is_dir():
            raise ExtError("local package missing", "package_missing")
        return path, None
    if typ == "subdir":
        base = Path(spec.get("path") or "")
        sub = spec.get("sub") or ""
        target = base / sub if sub else base
        if not target.is_dir():
            raise ExtError("subdirectory package missing", "package_missing")
        return target, None
    if typ == "staged":
        base = Path(repo) if repo is not None else REPO
        pkg = base / "site" / "skills" / "packages" / slug
        if not pkg.is_dir():
            raise ExtError("staged package missing", "package_missing")
        return pkg, None
    if not callable(fetcher):
        raise ExtError("source needs a fetcher", "source_unavailable")
    result = fetcher(spec)
    if isinstance(result, str):
        path = Path(result)
        if not path.is_dir():
            raise ExtError("fetched package missing", "package_missing")
        return path, None
    if isinstance(result, dict):
        if isinstance(result.get("files"), dict):
            return _materialize_files(result["files"]), None
        if result.get("path"):
            path = Path(str(result["path"]))
            if not path.is_dir():
                raise ExtError("fetched package missing", "package_missing")
            return path, None
    raise ExtError("fetcher returned no package", "source_unavailable")


def list_skills(*, state: Path | str | None = None,
                repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root, SKILLS_FILE, "skills")
    rows = []
    for slug, row in doc["skills"].items():
        rows.append({"slug": slug, **{k: v for k, v in row.items()
                                      if k != "slug"}})
    rows.sort(key=lambda r: str(r.get("slug")))
    return {"ok": True, "skills": rows, "count": len(rows)}


def install_skill(slug: str, source, *, fetcher=None,
                  state: Path | str | None = None,
                  repo: Path | None = None,
                  now: float | None = None) -> dict:
    """Install one skill from a validated source through skillguard review.

    Returns only skills actually placed on disk and recorded in the registry.
    Replacing an existing skill backs up its old tree first."""
    now = float(now if now is not None else time.time())
    clean = str(slug or "").strip()
    if not SKILL_SLUG_RE.match(clean) or len(clean) > 64:
        raise ExtError("slug must be lowercase hyphenated", "bad_slug")
    spec = parse_source(source)
    from mycore import skillguard
    if skillguard.is_revoked(clean):
        raise ExtError("skill is revoked", "revoked")
    pkg, temp_dir = _resolve_source_dir(clean, spec, repo=repo, fetcher=fetcher)
    try:
        review = skillguard.review_package(pkg, clean, source=spec["type"])
        if not review.get("ok"):
            raise ExtError(
                f"review failed: {review.get('reason') or 'blocked'}",
                "review_failed", detail=review)
        meta = _skill_meta(pkg)
        deps = _dep_plan(pkg)
        root = _state_dir(repo, state)
        with _LOCK:
            doc = _load(root, SKILLS_FILE, "skills")
            if clean not in doc["skills"] and len(doc["skills"]) >= MAX_SKILLS:
                raise ExtError("too many installed skills", "too_many")
            installed_root = _private(_private(root) / INSTALLED)
            dest = installed_root / clean
            backup_dir = None
            backup_files = 0
            if dest.exists():
                backups_root = _private(_private(root) / BACKUPS)
                backup_dir = backups_root / clean / f"{int(now * 1000):013d}"
                _private(_private(backups_root) / clean)
                if backup_dir.exists():
                    shutil.rmtree(backup_dir)
                shutil.copytree(dest, backup_dir)
                _secure_tree(backup_dir)
                backup_files = _count_files(backup_dir)
                shutil.rmtree(dest)
            shutil.copytree(pkg, dest)
            _secure_tree(dest)
            files = _count_files(dest)
            digest = _tree_digest(dest)
            entry = {
                "slug": clean, "source": spec["type"],
                "source_ref": str(spec.get("path") or spec.get("ref")
                                  or spec.get("slug") or spec.get("name")
                                  or spec.get("url") or spec.get("package")
                                  or "")[:200],
                "files": files, "digest": digest,
                "installed_at": now,
                "backup": backup_dir.name if backup_dir else "",
                "backup_files": backup_files,
                "constraints": meta["constraints"],
                "program": meta["program"],
                "program_confirmed": False,
                "review": {"ok": True, "files": review.get("file_count", 0),
                           "findings": len(review.get("findings") or [])},
            }
            doc["skills"][clean] = entry
            _save(root, SKILLS_FILE, doc)
        return {"ok": True, "installed": [clean], "slug": clean,
                "files": files, "digest": digest,
                "source": spec["type"],
                "backup": bool(backup_dir),
                "backup_files": backup_files,
                "constraints": meta["constraints"],
                "program": meta["program"],
                "dependencies": deps}
    finally:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)


def uninstall_skill(slug: str, *, state: Path | str | None = None,
                    repo: Path | None = None) -> dict:
    """Remove exactly the installed tree, its backups and registry row."""
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root, SKILLS_FILE, "skills")
        entry = doc["skills"].get(str(slug or ""))
        installed_root = root / INSTALLED
        dest = installed_root / str(slug or "")
        inside = False
        try:
            inside = dest.resolve().parent == installed_root.resolve()
        except OSError:
            inside = False
        if entry is None and not (dest.is_dir() and inside):
            raise ExtError("skill not installed", "not_found")
        removed = 0
        backups_removed = 0
        if dest.is_dir() and inside:
            removed = _count_files(dest)
            shutil.rmtree(dest)
        backup_root = root / BACKUPS / str(slug or "")
        if backup_root.is_dir():
            try:
                inside_b = backup_root.resolve().parent == (
                    root / BACKUPS).resolve()
            except OSError:
                inside_b = False
            if inside_b:
                backups_removed = _count_files(backup_root)
                shutil.rmtree(backup_root)
        doc["skills"].pop(str(slug or ""), None)
        _save(root, SKILLS_FILE, doc)
    return {"ok": True, "slug": slug, "removed": removed,
            "backups_removed": backups_removed}


def confirm_program_skill(slug: str, approved: bool, *,
                          state: Path | str | None = None,
                          repo: Path | None = None,
                          now: float | None = None) -> dict:
    if not isinstance(approved, bool):
        raise ExtError("approved must be a boolean", "bad_flag")
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root, SKILLS_FILE, "skills")
        entry = doc["skills"].get(str(slug or ""))
        if not entry:
            raise ExtError("skill not installed", "not_found")
        entry["program_confirmed"] = approved
        entry["program_confirmed_at"] = now
        _save(root, SKILLS_FILE, doc)
    return {"ok": True, "slug": slug, "program": bool(entry.get("program")),
            "confirmed": approved}


def launch_skill(slug: str, launcher=None, *, state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    """Gate program skills behind first-launch confirmation, then launch."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    doc = _load(root, SKILLS_FILE, "skills")
    entry = doc["skills"].get(str(slug or ""))
    if not entry:
        raise ExtError("skill not installed", "not_found")
    dest = root / INSTALLED / str(slug)
    if not dest.is_dir():
        raise ExtError("installed tree missing", "not_found")
    if entry.get("program") and not entry.get("program_confirmed"):
        raise ExtError("program skill needs first-launch confirmation",
                       "program_confirmation_required")
    result = None
    if callable(launcher):
        result = launcher({"slug": slug, "path": str(dest),
                           "constraints": entry.get("constraints") or {}})
    entry["last_launched_at"] = now
    doc["skills"][slug] = entry
    _save(root, SKILLS_FILE, doc)
    return {"ok": True, "slug": slug, "launched": callable(launcher),
            "result": result}


def check_skill_action(slug: str, action, *, permitted_tools=None,
                       state: Path | str | None = None,
                       repo: Path | None = None) -> dict:
    """Hard must/must_not gate. Only denies; permissions/approval still apply."""
    root = _state_dir(repo, state)
    entry = _load(root, SKILLS_FILE, "skills")["skills"].get(str(slug or ""))
    if not entry:
        raise ExtError("skill not installed", "not_found")
    tool = str((action or {}).get("tool") if isinstance(action, dict)
               else action or "").strip()
    constraints = entry.get("constraints") or {}
    must = [str(x) for x in constraints.get("must") or []]
    must_not = [str(x) for x in constraints.get("must_not") or []]
    violations: list[str] = []
    if not tool:
        violations.append("missing_tool")
    if tool and tool in must_not:
        violations.append("must_not")
    if must and tool not in must:
        violations.append("not_in_must")
    if permitted_tools is not None and tool not in set(permitted_tools):
        violations.append("tool_not_permitted")
    allowed = not violations
    return {"ok": True, "slug": slug, "tool": tool, "allowed": allowed,
            "violations": violations,
            "note": "tool permissions and approvals still apply"}
