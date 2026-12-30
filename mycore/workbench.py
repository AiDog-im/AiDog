"""Local workbench: bounded previews, reversible edits and project spaces
(SSOT Phase D E-AIVY-4).

Previews are metadata/bounded text only (no binary dump); edits preserve the
file's newline style, record a 0600 before/after history, and undo refuses if
the disk file changed since the edit. Projects live in a fixed folder layout
with a persisted current-project pointer and bounded journal.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import mimetypes
import os
import re
import time
from pathlib import Path

PREVIEW_MAX_BYTES = 8 * 1024 * 1024
PREVIEW_CHARS = 4000
CSV_ROWS = 20
HISTORY_KEEP = 20
HISTORY_TTL_S = 7 * 24 * 3600
PROJECT_DIRS = ("todo", "doing", "done", "reminders", "archive", "reference",
                "admin", "tmp")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,60}$")


class WorkbenchError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _state_root(state_dir=None) -> Path:
    if state_dir is not None:
        return Path(state_dir)
    from lib import profile_paths as pp
    return pp.state_dir(Path(__file__).resolve().parent.parent)


def _atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_json(path: Path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data
    except (OSError, ValueError):
        return default


def preview(path, *, max_chars: int = PREVIEW_CHARS) -> dict:
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return {"ok": False, "error": "file_not_found"}
    if not p.is_file():
        return {"ok": False, "error": "not_a_file"}
    if st.st_size > PREVIEW_MAX_BYTES:
        return {"ok": False, "error": "file_too_large", "bytes": st.st_size}
    mime, _ = mimetypes.guess_type(str(p))
    mime = mime or "application/octet-stream"
    low = p.suffix.lower()
    base = {"ok": True, "name": p.name, "bytes": st.st_size,
            "mime": mime, "truncated": False}
    if mime.startswith("image/") or mime.startswith("video/") or \
            mime.startswith("audio/"):
        kind = ("image" if mime.startswith("image/") else
                "video" if mime.startswith("video/") else "audio")
        return {**base, "kind": kind}
    if low == ".pdf" or mime == "application/pdf":
        return {**base, "kind": "pdf"}
    try:
        raw = p.read_bytes()
    except OSError:
        return {"ok": False, "error": "read_failed"}
    text = raw.decode("utf-8", "replace")
    limit = max(100, min(int(max_chars or PREVIEW_CHARS), 20000))
    if low in (".csv", ".tsv"):
        delim = "\t" if low == ".tsv" else ","
        rows = []
        try:
            for i, row in enumerate(csv.reader(io.StringIO(text),
                                               delimiter=delim)):
                if i >= CSV_ROWS:
                    break
                rows.append(row[:40])
        except Exception:  # noqa: BLE001
            rows = []
        return {**base, "kind": "table", "rows": rows,
                "columns": len(rows[0]) if rows else 0}
    if low in (".md", ".markdown"):
        kind = "markdown"
    elif low in (".html", ".htm"):
        kind = "html"
    elif low in (".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".c",
                 ".h", ".cpp", ".java", ".rb", ".sh", ".json", ".yml",
                 ".yaml", ".toml", ".xml", ".css", ".sql"):
        kind = "code"
    else:
        kind = "text"
    body = text[:limit]
    return {**base, "kind": kind, "text": body,
            "truncated": len(text) > limit}


# ------------------------------------------------------------- edit/undo ---

def _hist_root(state_dir) -> Path:
    return _state_root(state_dir) / "workbench" / "history"


def _hist_index(path: Path) -> Path:
    return path.with_suffix(".json")


def _key_for(path: Path) -> str:
    return hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:32]


def _history_file(path: Path, state_dir) -> Path:
    return _hist_root(state_dir) / (_key_for(path) + ".json")


def _newline_style(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _to_style(text: str, style: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized if style == "\n" else normalized.replace("\n", "\r\n")


def _load_history(path: Path, state_dir) -> list[dict]:
    doc = _read_json(_history_file(path, state_dir), {"entries": []})
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        return []
    return [e for e in doc["entries"] if isinstance(e, dict)]


def _save_history(path: Path, state_dir, entries: list[dict]) -> None:
    _atomic_write(_history_file(path, state_dir),
                  json.dumps({"path": str(path), "entries": entries[-HISTORY_KEEP:]},
                             ensure_ascii=False).encode("utf-8"))


def apply_edit(path, new_text: str, *, state_dir=None, now=None,
               action: str = "edit") -> dict:
    p = Path(path)
    if not isinstance(new_text, str):
        raise WorkbenchError("new_text_must_be_string")
    if p.stat().st_size > PREVIEW_MAX_BYTES if p.exists() else False:
        raise WorkbenchError("file_too_large")
    before = p.read_bytes() if p.exists() else b""
    before_text = before.decode("utf-8", "replace")
    style = _newline_style(before_text) if before_text else "\n"
    encoded = _to_style(new_text, style).encode("utf-8")
    after_sha = _sha(encoded)
    before_sha = _sha(before)
    stamp = float(now if now is not None else time.time())
    entries = _load_history(p, state_dir)
    before_file = _hist_root(state_dir) / _key_for(p) / ("before-" + str(len(entries)) + ".bin")
    _atomic_write(before_file, before)
    entries.append({"id": len(entries) + 1, "at": stamp, "action": str(action)[:40],
                    "before_sha": before_sha, "after_sha": after_sha,
                    "before_file": before_file.name, "style": "crlf" if style == "\r\n" else "lf"})
    _save_history(p, state_dir, entries)
    _atomic_write(p, encoded, mode=0o600)
    return {"ok": True, "path": str(p), "bytes": len(encoded),
            "before_sha": before_sha, "after_sha": after_sha,
            "history_count": len(entries[-HISTORY_KEEP:])}


def history(path, *, state_dir=None) -> list[dict]:
    p = Path(path)
    return list(_load_history(p, state_dir))


def undo_last(path, *, state_dir=None, now=None) -> dict:
    p = Path(path)
    entries = _load_history(p, state_dir)
    stamp = float(now if now is not None else time.time())
    valid = [e for e in entries if stamp - float(e.get("at") or 0)
             <= HISTORY_TTL_S]
    if not valid:
        raise WorkbenchError("nothing_to_undo")
    entry = valid[-1]
    try:
        current = p.read_bytes()
    except OSError:
        raise WorkbenchError("file_missing") from None
    if _sha(current) != entry.get("after_sha"):
        raise WorkbenchError("file_changed_since")
    before_path = _hist_root(state_dir) / _key_for(p) / str(entry.get("before_file"))
    try:
        before = before_path.read_bytes()
    except OSError:
        raise WorkbenchError("snapshot_missing") from None
    _atomic_write(p, before, mode=0o600)
    entries.remove(entry)
    _save_history(p, state_dir, entries)
    return {"ok": True, "restored_sha": entry.get("before_sha"),
            "remaining": len(entries)}


# ----------------------------------------------------------- project space ---

def _projects_file(state_dir) -> Path:
    return _state_root(state_dir) / "projects" / "projects.json"


def _load_projects(state_dir) -> dict:
    doc = _read_json(_projects_file(state_dir),
                     {"projects": {}, "current": "", "journal": []})
    if not isinstance(doc, dict):
        doc = {}
    doc.setdefault("projects", {})
    doc.setdefault("current", "")
    doc.setdefault("journal", [])
    return doc


def _save_projects(state_dir, doc: dict) -> None:
    _atomic_write(_projects_file(state_dir),
                  json.dumps(doc, ensure_ascii=False).encode("utf-8"))


def register_project(name: str, root, *, state_dir=None, now=None) -> dict:
    nm = str(name or "").strip()
    if not _NAME_RE.match(nm):
        raise WorkbenchError("bad_project_name")
    rp = Path(root).expanduser().resolve()
    rp.mkdir(parents=True, exist_ok=True)
    for sub in PROJECT_DIRS:
        d = rp / sub
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    doc = _load_projects(state_dir)
    stamp = float(now if now is not None else time.time())
    pid = hashlib.sha256((nm + "|" + str(rp)).encode("utf-8")).hexdigest()[:12]
    doc["projects"][pid] = {"id": pid, "name": nm, "root": str(rp),
                            "created_at": stamp, "dirs": list(PROJECT_DIRS)}
    doc["current"] = pid
    _save_projects(state_dir, doc)
    return {"ok": True, "project": doc["projects"][pid]}


def switch_project(project_id: str, *, state_dir=None) -> dict:
    doc = _load_projects(state_dir)
    pid = str(project_id or "").strip()
    if pid not in doc["projects"]:
        raise WorkbenchError("unknown_project")
    doc["current"] = pid
    _save_projects(state_dir, doc)
    return {"ok": True, "current": pid}


def current_project(state_dir=None) -> dict | None:
    doc = _load_projects(state_dir)
    pid = doc.get("current") or ""
    row = doc["projects"].get(pid)
    return dict(row) if isinstance(row, dict) else None


def journal_entry(note: str, *, state_dir=None, now=None) -> dict:
    text = " ".join(str(note or "").split())[:500]
    if not text:
        raise WorkbenchError("empty_note")
    doc = _load_projects(state_dir)
    pid = doc.get("current") or ""
    if not pid:
        raise WorkbenchError("no_current_project")
    row = {"at": float(now if now is not None else time.time()),
           "project": pid, "note": text}
    doc["journal"] = (doc.get("journal") or [])[-100:] + [row]
    _save_projects(state_dir, doc)
    return {"ok": True, "entry": row}
