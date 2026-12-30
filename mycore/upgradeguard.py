"""mycore.upgradeguard — data separation, upgrade backup, repair and recovery.

Product safety helpers used around installs, upgrades and startup:

  * verify_separation: checks that user data (state/secrets) lives outside
    the program tree and that secrets are not world-readable.
  * prepare_upgrade: copies every existing data area (settings, memory,
    skills, tasks, config, access/owner data — whatever paths the caller
    names) into a private backup directory with a sha256 manifest before an
    upgrade; restore_backup verifies digests then restores.
  * load_or_repair: reads a JSON config. BOM and trailing commas are
    repaired in place; when a document cannot be repaired it is archived
    byte-for-byte (never silently deleted) and a fresh default is written
    with a rebuild guide.
  * uninstall_plan: keeps data or removes everything only after an explicit
    confirmation, always reporting the exact locations.
  * compare_versions / update_notice: honest update availability and a safe
    download link.
  * step_progress / advance_step: startup/upgrade step progress.
  * parse_proxy / proxy_env: HTTP(S) and SOCKS5/SOCKS5H proxy support with
    validation (no credential echo).
  * reconnect_tick / reconnect_due: exponential backoff recovery state for
    network/background components after a failure or restart.

Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

MAX_FILES = 5000
MAX_BACKUP_BYTES = 256 * 1024 * 1024
MAX_TEXT = 2 * 1024 * 1024
PROXY_SCHEMES = ("http", "https", "socks5", "socks5h")
DEFAULT_PROXY_PORT = {"http": 8080, "https": 8443, "socks5": 1080,
                      "socks5h": 1080}


class UpgradeError(RuntimeError):
    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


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


def _digest_tree(root: Path) -> tuple[int, int, str]:
    files = 0
    total = 0
    h = hashlib.sha256()
    if root.is_file():
        data = root.read_bytes()
        return 1, len(data), hashlib.sha256(data).hexdigest()
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        files += 1
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes()
        total += len(data)
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(data)
        h.update(b"\0")
        if files > MAX_FILES:
            raise UpgradeError("too many files", "too_large")
    return files, total, h.hexdigest()


# ------------------------------------------------ data/program separation --

def verify_separation(program_dir: str | Path, state_dir: str | Path,
                      secrets_path: str | Path | None = None) -> dict:
    """Check user data lives outside the program tree and secrets are 0600."""
    prog = Path(program_dir).resolve()
    state = Path(state_dir).resolve()
    inside = state == prog or state.is_relative_to(prog)
    checks = [{"name": "state_outside_program", "ok": not inside}]
    secret_ok = True
    mode = None
    if secrets_path is not None:
        sp = Path(secrets_path)
        try:
            mode = sp.stat().st_mode & 0o777
        except OSError:
            mode = None
        secret_ok = mode is not None and (mode & 0o077) == 0
        checks.append({"name": "secrets_private", "ok": secret_ok,
                       "mode": mode})
    return {"ok": not inside and secret_ok, "separated": not inside,
            "state_inside_program": inside,
            "secrets_mode": mode, "checks": checks,
            "program": str(prog), "state": str(state)}


# --------------------------------------------------------- upgrade backup ---

def prepare_upgrade(paths: dict, backup_dir: str | Path, *,
                    from_version: str = "", to_version: str = "",
                    now: float | None = None) -> dict:
    """Back up every existing data path with a sha256 manifest first."""
    now = float(now if now is not None else time.time())
    if not isinstance(paths, dict) or not paths:
        raise UpgradeError("paths must name data areas", "bad_paths")
    backup = Path(backup_dir)
    _private(backup)
    entries = []
    missing = []
    total_bytes = 0
    for name, raw_path in sorted(paths.items()):
        source = Path(raw_path)
        label = str(name)
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,40}", label):
            raise UpgradeError("bad data area name", "bad_paths")
        if not source.exists():
            missing.append(label)
            continue
        dest = backup / label
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        if source.is_dir():
            shutil.copytree(source, dest)
        else:
            shutil.copy2(source, dest)
        files, size, digest = _digest_tree(dest)
        total_bytes += size
        if total_bytes > MAX_BACKUP_BYTES:
            raise UpgradeError("backup exceeds size cap", "too_large")
        for p in dest.rglob("*"):
            if p.is_dir():
                try:
                    os.chmod(p, 0o700)
                except OSError:
                    pass
            elif p.is_file():
                try:
                    os.chmod(p, 0o600)
                except OSError:
                    pass
        entries.append({"name": label, "kind": "dir" if source.is_dir()
                        else "file", "files": files, "bytes": size,
                        "sha256": digest})
    manifest = {"version": 1, "created": now,
                "from_version": str(from_version or "")[:40],
                "to_version": str(to_version or "")[:40],
                "entries": entries, "missing": missing}
    _atomic_write(backup / "manifest.json",
                  json.dumps(manifest, ensure_ascii=True, sort_keys=True,
                             indent=1).encode("utf-8"))
    return {"ok": True, "backup_dir": str(backup), "manifest": manifest,
            "preserved": [e["name"] for e in entries],
            "missing": missing, "bytes": total_bytes}


def restore_backup(backup_dir: str | Path, target_root: str | Path, *,
                   only: list | None = None) -> dict:
    """Verify manifest digests, then restore entries under target_root."""
    backup = Path(backup_dir)
    target = _private(Path(target_root))
    try:
        manifest = json.loads((backup / "manifest.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        raise UpgradeError("backup manifest missing or unreadable",
                           "bad_manifest")
    entries = manifest.get("entries") if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        raise UpgradeError("backup manifest invalid", "bad_manifest")
    wanted = set(only) if only else None
    restored = []
    for entry in entries:
        name = str(entry.get("name") or "")
        if wanted is not None and name not in wanted:
            continue
        source = backup / name
        if not source.exists():
            raise UpgradeError(f"backup entry missing: {name}", "not_found")
        files, size, digest = _digest_tree(source)
        if digest != entry.get("sha256") or files != entry.get("files"):
            raise UpgradeError(f"backup digest mismatch: {name}",
                               "digest_mismatch")
        dest = target / name
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        if source.is_dir():
            shutil.copytree(source, dest)
        else:
            shutil.copy2(source, dest)
        restored.append(name)
    return {"ok": True, "restored": restored, "count": len(restored)}


# ------------------------------------------------- config repair / archive --

def _strip_trailing_commas(text: str) -> str:
    return re.sub(r",(\s*[}\]])", r"\1", text)


def load_or_repair(path: str | Path, *, default_factory=dict,
                   now: float | None = None) -> dict:
    """Load JSON; repair common damage, else archive original + fresh default.

    The original bytes are always archived before any rebuild (never silently
    deleted). Repaired documents keep an archive of the broken input too."""
    now = float(now if now is not None else time.time())
    target = Path(path)
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        fresh = default_factory() if callable(default_factory) else {}
        _atomic_write(target, json.dumps(fresh, ensure_ascii=True).encode())
        return {"ok": True, "repaired": False, "rebuilt": False,
                "created": True, "document": fresh, "archive": ""}
    except OSError:
        raise UpgradeError("config unreadable", "io_error")
    text = raw.decode("utf-8", "replace")
    try:
        doc = json.loads(text)
        return {"ok": True, "repaired": False, "rebuilt": False,
                "document": doc, "archive": ""}
    except (ValueError, TypeError):
        pass
    # repair attempt: BOM + trailing commas
    candidate = text.lstrip("\ufeff")
    candidate = _strip_trailing_commas(candidate)
    repaired_doc = None
    try:
        repaired_doc = json.loads(candidate)
    except (ValueError, TypeError):
        repaired_doc = None
    stamp = int(now * 1000)
    archive = target.with_name(f"{target.name}.broken-{stamp:013d}")
    bump = 0
    while archive.exists():
        bump += 1
        archive = target.with_name(f"{target.name}.broken-{stamp + bump:013d}")
    _atomic_write(archive, raw)
    if repaired_doc is not None:
        _atomic_write(target, json.dumps(repaired_doc, ensure_ascii=True,
                                         indent=1).encode("utf-8"))
        return {"ok": True, "repaired": True, "rebuilt": False,
                "document": repaired_doc, "archive": str(archive)}
    fresh = default_factory() if callable(default_factory) else {}
    _atomic_write(target, json.dumps(fresh, ensure_ascii=True,
                                     indent=1).encode("utf-8"))
    return {"ok": True, "repaired": False, "rebuilt": True,
            "document": fresh, "archive": str(archive),
            "guide": {"title": "Configuration could not be repaired",
                      "steps": ["A fresh default configuration was written.",
                                "The damaged file was archived beside it.",
                                "Review the guide and re-enter your settings."],
                      "archived_bytes": len(raw)}}


# -------------------------------------------------------------- uninstall --

def uninstall_plan(program_dir: str | Path, data_dir: str | Path,
                   secrets_path: str | Path | None = None) -> dict:
    """Describe the keep-data vs delete-everything choices and locations."""
    def _size(p: Path) -> int:
        try:
            if p.is_file():
                return p.stat().st_size
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        except OSError:
            return 0
    data = Path(data_dir)
    secrets = Path(secrets_path) if secrets_path is not None else None
    locations = [{"what": "program", "path": str(Path(program_dir)),
                  "bytes": _size(Path(program_dir))},
                 {"what": "data", "path": str(data), "bytes": _size(data)}]
    if secrets is not None:
        locations.append({"what": "secrets", "path": str(secrets),
                          "bytes": _size(secrets)})
    return {"ok": True, "locations": locations,
            "choices": [
                {"id": "keep_data", "label": "Keep my data",
                 "detail": "Removes the program only; data and secrets stay."},
                {"id": "delete_all", "label": "Delete everything",
                 "detail": "Removes the program, data and secrets."}],
            "ask": "Keep your data or delete everything?"}


def apply_uninstall(program_dir: str | Path, data_dir: str | Path,
                    secrets_path: str | Path | None, *, keep_data: bool,
                    confirm: str = "") -> dict:
    """Execute an uninstall choice; requires confirm == 'UNINSTALL'."""
    if confirm != "UNINSTALL":
        raise UpgradeError("uninstall requires explicit confirmation",
                           "needs_confirm")
    if not isinstance(keep_data, bool):
        raise UpgradeError("keep_data must be true or false", "bad_flag")
    removed: list[str] = []
    kept: list[str] = []
    targets = [("program", Path(program_dir), True),
               ("data", Path(data_dir), not keep_data)]
    if secrets_path is not None:
        targets.append(("secrets", Path(secrets_path), not keep_data))
    for name, path, should_remove in targets:
        if should_remove:
            if path.exists():
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                removed.append(str(path))
        elif path.exists():
            kept.append(str(path))
    return {"ok": True, "keep_data": keep_data, "removed": removed,
            "kept": kept}


# ------------------------------------------------------------ update notice -

_VER_RE = re.compile(r"^v?([0-9]+)\.([0-9]+)\.([0-9]+)$")


def compare_versions(current: str, latest: str) -> int:
    def parts(v: str) -> tuple[int, int, int]:
        m = _VER_RE.match(str(v or "").strip())
        if not m:
            raise UpgradeError("bad version string", "bad_version")
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    a, b = parts(current), parts(latest)
    return -1 if a < b else (1 if a > b else 0)


def update_notice(current: str, latest: str, download_url: str = "",
                  notes: str = "") -> dict:
    cmp = compare_versions(current, latest)
    url = str(download_url or "").strip()
    safe_url = bool(url) and urlsplit_ok(url, ("http", "https"))
    return {"ok": True, "current": current, "latest": latest,
            "available": cmp < 0,
            "up_to_date": cmp >= 0,
            "download_url": url if safe_url else "",
            "url_safe": safe_url,
            "notes": str(notes or "").strip()[:2000],
            "label": (f"Version {latest} is available" if cmp < 0
                      else "Up to date")}


def urlsplit_ok(url: str, schemes=("http", "https")) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme in schemes and bool(parsed.netloc)


# --------------------------------------------------------- step progress ----

def step_progress(steps) -> dict:
    """Compute percent/label from [{'name','state'}] (done/running/waiting)."""
    if not isinstance(steps, (list, tuple)):
        raise UpgradeError("steps must be a list", "bad_steps")
    rows = []
    done = 0
    running = 0
    failed = 0
    for item in steps:
        if isinstance(item, dict):
            name = str(item.get("name") or "")
            state = str(item.get("state") or "pending")
        else:
            name = str(item or "")
            state = "pending"
        if state not in ("pending", "running", "done", "failed"):
            state = "pending"
        if state == "done":
            done += 1
        elif state == "running":
            running += 1
        elif state == "failed":
            failed += 1
        rows.append({"name": name, "state": state})
    total = len(rows)
    percent = 0 if not total else int(round(
        (done + (0.5 if running and not failed else 0.0)) * 100.0 / total))
    if failed:
        label = f"failed at {failed} of {total}"
    elif total and done == total:
        label = "done"
    else:
        label = f"{done} of {total}"
    return {"ok": True, "steps": rows, "total": total, "done": done,
            "running": running, "failed": failed, "percent": percent,
            "label": label}


def advance_step(steps, name: str, state: str) -> dict:
    """Return a new step list with one named step advanced."""
    if state not in ("pending", "running", "done", "failed"):
        raise UpgradeError("unknown step state", "bad_state")
    rows = []
    found = False
    for item in steps or []:
        if isinstance(item, dict):
            row = dict(item)
        else:
            row = {"name": str(item or ""), "state": "pending"}
        if str(row.get("name")) == str(name):
            row["state"] = state
            found = True
        rows.append(row)
    if not found:
        raise UpgradeError("unknown step", "not_found")
    return {"ok": True, **step_progress(rows)}


# ----------------------------------------------------------- proxy parse ----

def parse_proxy(url: str) -> dict:
    """Validate an HTTP(S)/SOCKS5 proxy URL without echoing credentials."""
    text = str(url or "").strip()
    if not text:
        return {"ok": True, "enabled": False, "scheme": "", "host": "",
                "port": None, "socks": False, "auth": False}
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        raise UpgradeError("bad proxy url", "bad_proxy")
    scheme = (parsed.scheme or "").lower()
    if scheme not in PROXY_SCHEMES:
        raise UpgradeError("proxy scheme must be http, https, socks5 or "
                           "socks5h", "bad_proxy")
    host = (parsed.hostname or "").strip()
    if not host:
        raise UpgradeError("proxy host is required", "bad_proxy")
    try:
        port = parsed.port or DEFAULT_PROXY_PORT[scheme]
    except ValueError:
        raise UpgradeError("bad proxy port", "bad_proxy")
    if not 1 <= port <= 65535:
        raise UpgradeError("bad proxy port", "bad_proxy")
    return {"ok": True, "enabled": True, "scheme": scheme, "host": host,
            "port": port, "socks": scheme.startswith("socks5"),
            "auth": bool(parsed.username or parsed.password)}


def proxy_env(url: str) -> dict:
    """Environment variables for the configured proxy (values not echoed)."""
    parsed = parse_proxy(url)
    if not parsed.get("enabled"):
        return {"ok": True, "env": {"HTTP_PROXY": "", "HTTPS_PROXY": "",
                                    "ALL_PROXY": "", "NO_PROXY":
                                    "127.0.0.1,localhost,::1"}}
    host = parsed["host"]
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    value = f"{parsed['scheme']}://{host}:{parsed['port']}"
    return {"ok": True, "env": {"HTTP_PROXY": value, "HTTPS_PROXY": value,
                                "ALL_PROXY": value,
                                "NO_PROXY": "127.0.0.1,localhost,::1"}}


# ------------------------------------------------------ reconnect backoff ---

def backoff_delay(attempt: int, *, base: float = 1.0,
                  cap: float = 60.0) -> float:
    if isinstance(attempt, bool):
        raise UpgradeError("attempt must be an integer", "bad_attempt")
    try:
        n = int(attempt)
    except (TypeError, ValueError):
        raise UpgradeError("attempt must be an integer", "bad_attempt")
    n = max(1, n)
    return float(min(cap, base * (2 ** (n - 1))))


def reconnect_tick(state: dict, component: str, ok: bool, *,
                   now: float | None = None, base: float = 1.0,
                   cap: float = 60.0) -> dict:
    """Update reconnect state for one component after success/failure."""
    now = float(now if now is not None else time.time())
    rows = dict(state or {})
    row = dict(rows.get(component) or {"attempts": 0, "next_at": 0.0,
                                       "status": "new"})
    if ok:
        row.update({"attempts": 0, "next_at": 0.0, "status": "connected",
                    "connected_at": now, "last_error_at": None})
    else:
        attempts = int(row.get("attempts") or 0) + 1
        row.update({"attempts": attempts,
                    "next_at": now + backoff_delay(attempts, base=base,
                                                   cap=cap),
                    "status": "retrying", "last_error_at": now})
    rows[component] = row
    return {"ok": True, "state": rows, "component": component,
            "reconnect_delay": (backoff_delay(row["attempts"], base=base,
                                              cap=cap)
                                if row["attempts"] else 0.0)}


def reconnect_due(state: dict, now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    due = []
    for name, row in sorted((state or {}).items()):
        if not isinstance(row, dict):
            continue
        if row.get("status") != "connected" and float(
                row.get("next_at") or 0) <= now:
            due.append({"component": name,
                        "attempts": int(row.get("attempts") or 0)})
    return {"ok": True, "due": due, "count": len(due)}
