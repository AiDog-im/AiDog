"""mycore.workmerge — isolated employee edits, reviewer gate, merge and undo.

Employee file edits are proposed into an isolated change record first: the
original file is NOT touched until a reviewer approves and ``merge_change``
runs. Every change carries a line-level unified diff, old/new digests and a
0600 backup of the pre-merge file. A merge can be undone inside 7 days only
while the file still equals what the merge wrote (a later edit is never
overwritten).

Direct original-file writes are reserved for employees whose
``run_commands`` flag is explicitly enabled; the result is recorded as a
merged change (with the same undo window) and marked ``direct: true``.

State: ``<state>/workmerge/changes.json`` plus ``backups/<id>.old`` (0600
files, 0700 folders, atomic replace writes). Bounded to 200 changes.
Stdlib only. English source (repo i18n policy).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "workmerge"
FILE_NAME = "changes.json"
BACKUPS = "backups"
UNDO_WINDOW_SEC = 7 * 86400
MAX_CHANGES = 200
MAX_TEXT = 512 * 1024
MAX_DIFF = 400

STATUSES = ("pending_review", "approved", "rejected", "pending_merge",
            "merged", "undone")

_LOCK = threading.RLock()


class WorkError(RuntimeError):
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


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load(root: Path) -> dict:
    path = root / FILE_NAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"version": 1, "changes": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("changes"), dict):
        return {"version": 1, "changes": {}}
    return doc


def _save(root: Path, doc: dict) -> None:
    changes = doc.get("changes") if isinstance(doc.get("changes"), dict) else {}
    if len(changes) > MAX_CHANGES:
        order = sorted(changes.values(),
                       key=lambda c: float(c.get("updated") or 0))
        for row in order[:len(changes) - MAX_CHANGES]:
            changes.pop(row.get("id"), None)
    doc["changes"] = changes
    path = _private(root) / FILE_NAME
    _atomic_write(path, json.dumps(doc, ensure_ascii=True, sort_keys=True,
                                   indent=1).encode("utf-8"))


def _diff(old: str, new: str, label: str) -> tuple[str, dict]:
    old_lines = old.splitlines()
    new_lines = new.splitlines()
    diff_lines = list(difflib.unified_diff(old_lines, new_lines,
                                           fromfile="a/" + label,
                                           tofile="b/" + label, lineterm=""))
    added = sum(1 for ln in diff_lines
                if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff_lines
                  if ln.startswith("-") and not ln.startswith("---"))
    if len(diff_lines) > MAX_DIFF:
        diff_lines = diff_lines[:MAX_DIFF] + ["... [diff truncated]"]
    return "\n".join(diff_lines), {"added": added, "removed": removed,
                                   "truncated": len(diff_lines) >= MAX_DIFF}


def _resolve_target(target: str, root: Path | None,
                    repo: Path | None) -> tuple[Path, Path, str]:
    base = Path(root) if root is not None else (
        Path(repo) if repo is not None else REPO)
    base = base.resolve()
    raw = str(target or "").strip()
    if not raw:
        raise WorkError("target path is required", "bad_path")
    candidate = Path(raw)
    path = candidate.resolve() if candidate.is_absolute() else (
        base / candidate).resolve()
    if not path.is_relative_to(base):
        raise WorkError("target is outside the workspace root", "outside_workspace")
    try:
        rel = path.relative_to(base).as_posix()
    except ValueError:
        raise WorkError("target is outside the workspace root",
                        "outside_workspace")
    if not rel or rel.startswith("../"):
        raise WorkError("bad target path", "bad_path")
    return base, path, rel


def _read_target(path: Path) -> tuple[str, bool]:
    try:
        return path.read_text(encoding="utf-8"), True
    except FileNotFoundError:
        return "", False
    except OSError:
        raise WorkError("target is not readable", "io_error")


def _backup_path(root: Path, change_id: str) -> Path:
    return _private(_private(root) / BACKUPS) / f"{change_id}.old"


def _new_change(root: Path, doc: dict, *, emp_id: str, path: Path, rel: str,
                old: str, new: str, summary: str, task_id: str,
                review_required: bool, direct: bool, now: float) -> dict:
    cid = "wm_" + uuid.uuid4().hex[:8]
    label = rel
    diff_text, stats = _diff(old, new, label)
    row = {
        "id": cid, "employee_id": str(emp_id or "owner")[:80],
        "target": rel, "summary": str(summary or "")[:400],
        "task_id": str(task_id or "")[:80],
        "old_digest": _digest(old), "new_digest": _digest(new),
        "old_existed": True, "new_text": new, "old_text": old,
        "diff": diff_text, "stats": stats,
        "review_required": bool(review_required),
        "review": None, "direct": bool(direct),
        "status": "merged" if direct else (
            "pending_review" if review_required else "pending_merge"),
        "created": now, "updated": now, "merged_at": now if direct else None,
        "undone_at": None,
    }
    doc["changes"][cid] = row
    return row


def _public(row: dict, include_text: bool = False) -> dict:
    out = {k: v for k, v in row.items()
           if k not in ("old_text", "new_text")}
    if include_text:
        out["old_text"] = row.get("old_text", "")
        out["new_text"] = row.get("new_text", "")
    return out


def propose_change(emp_id: str, target: str, new_text: str, *,
                   root: Path | str | None = None,
                   repo: Path | None = None,
                   summary: str = "", task_id: str = "",
                   review_required: bool = True,
                   state: Path | str | None = None,
                   now: float | None = None) -> dict:
    """Propose an isolated edit; the file on disk is untouched."""
    now = float(now if now is not None else time.time())
    text = "" if new_text is None else str(new_text)
    if len(text) > MAX_TEXT:
        raise WorkError("new text too large", "too_large")
    base, path, rel = _resolve_target(target, root, repo)
    old, existed = _read_target(path)
    if not existed:
        old = ""
    if old == text:
        raise WorkError("new text is identical to the current file",
                        "no_change")
    root_state = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root_state)
        row = _new_change(root_state, doc, emp_id=emp_id, path=path, rel=rel,
                          old=old, new=text, summary=summary,
                          task_id=task_id, review_required=review_required,
                          direct=False, now=now)
        row["old_existed"] = existed
        row["workspace_root"] = str(base)
        _save(root_state, doc)
    return {"ok": True, "change": _public(row), "diff": row["diff"]}


def direct_write(emp_id: str, target: str, new_text: str, *,
                 root: Path | str | None = None, repo: Path | None = None,
                 summary: str = "", state: Path | str | None = None,
                 now: float | None = None) -> dict:
    """Write the original file only when the employee's run_commands flag
    is explicitly enabled; records a merged change for 7-day undo."""
    from mycore import teamrooms
    from pathlib import Path as _P
    base_dir = _P(state) if state is not None else None
    allowed = False
    for row in teamrooms.list_employees(state_dir=base_dir)["employees"]:
        if row.get("id") == str(emp_id or "") and row.get("run_commands") is True:
            allowed = True
            break
    if not allowed:
        raise WorkError("run_commands is not enabled for this employee",
                        "commands_disabled")
    now = float(now if now is not None else time.time())
    text = "" if new_text is None else str(new_text)
    if len(text) > MAX_TEXT:
        raise WorkError("new text too large", "too_large")
    base, path, rel = _resolve_target(target, root, repo)
    old, existed = _read_target(path)
    if existed and old == text:
        raise WorkError("new text is identical to the current file",
                        "no_change")
    root_state = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root_state)
        row = _new_change(root_state, doc, emp_id=emp_id, path=path, rel=rel,
                          old=old if existed else "", new=text,
                          summary=summary, task_id="",
                          review_required=False, direct=True, now=now)
        row["old_existed"] = existed
        row["workspace_root"] = str(base)
        _atomic_write(_backup_path(root_state, row["id"]),
                      (old if existed else "").encode("utf-8"))
        mode = 0o644
        if existed:
            try:
                mode = path.stat().st_mode & 0o777
            except OSError:
                mode = 0o644
        _atomic_write(path, text.encode("utf-8"), mode)
        row["warned"] = "direct original write"
        _save(root_state, doc)
    return {"ok": True, "change": _public(row), "diff": row["diff"],
            "direct": True}


def submit_review(change_id: str, reviewer_id: str, approved: bool, *,
                  note: str = "", state: Path | str | None = None,
                  repo: Path | None = None, now: float | None = None) -> dict:
    """Reviewer gate: only a reviewer role may approve or reject a change."""
    now = float(now if now is not None else time.time())
    if not isinstance(approved, bool):
        raise WorkError("approved must be a boolean", "bad_flag")
    from mycore import teamrooms
    base_dir = Path(state) if state is not None else None
    try:
        gate = teamrooms.reviewer_gate(str(reviewer_id or ""),
                                       state_dir=base_dir)
    except Exception:
        gate = {"is_reviewer": False}
    if not gate.get("is_reviewer"):
        raise WorkError("reviewer role required", "not_reviewer")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        row = doc["changes"].get(str(change_id or ""))
        if not isinstance(row, dict):
            raise WorkError("change not found", "not_found")
        if row.get("status") not in ("pending_review", "approved", "rejected"):
            raise WorkError("change is not awaiting review", "bad_state")
        row["review"] = {"by": str(reviewer_id), "approved": approved,
                         "note": str(note or "")[:400], "at": now}
        row["status"] = "approved" if approved else "rejected"
        row["updated"] = now
        doc["changes"][change_id] = row
        _save(root, doc)
    return {"ok": True, "change": _public(row)}


def merge_change(change_id: str, *, reviewer_id: str = "",
                 state: Path | str | None = None,
                 repo: Path | None = None,
                 now: float | None = None) -> dict:
    """Apply an approved change (or unreviewed pending_merge) atomically.

    Refuses when review is required and missing, or when the target changed
    since the proposal (base digest mismatch) — never overwrites unseen edits.
    """
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        row = doc["changes"].get(str(change_id or ""))
        if not isinstance(row, dict):
            raise WorkError("change not found", "not_found")
        status = row.get("status")
        if status == "merged":
            return {"ok": True, "change": _public(row), "already": True}
        if status == "undone":
            raise WorkError("change was undone", "bad_state")
        if row.get("review_required"):
            if status != "approved":
                raise WorkError("reviewer approval is required",
                                "review_required")
            if reviewer_id and (row.get("review") or {}).get("by") != reviewer_id:
                gate = None
                try:
                    from mycore import teamrooms
                    gate = teamrooms.reviewer_gate(
                        str(reviewer_id or ""),
                        state_dir=Path(state) if state is not None else None)
                except Exception:
                    gate = {"is_reviewer": False}
                if not gate.get("is_reviewer"):
                    raise WorkError("reviewer role required", "not_reviewer")
        elif status not in ("pending_merge", "approved"):
            raise WorkError("change is not mergeable", "bad_state")
        base = Path(row.get("workspace_root") or (Path(repo) if repo else REPO))
        path = (base / row["target"]).resolve()
        if not path.is_relative_to(base.resolve()):
            raise WorkError("target escaped the workspace", "outside_workspace")
        current, existed = _read_target(path)
        if not existed:
            current = ""
        if _digest(current) != row.get("old_digest"):
            raise WorkError("target changed since the proposal",
                            "target_changed")
        backup = _backup_path(root, row["id"])
        _atomic_write(backup, current.encode("utf-8"))
        mode = 0o644
        if existed:
            try:
                mode = path.stat().st_mode & 0o777
            except OSError:
                mode = 0o644
        _atomic_write(path, str(row.get("new_text", "")).encode("utf-8"),
                      mode)
        row["status"] = "merged"
        row["merged_at"] = now
        row["updated"] = now
        row["old_existed"] = existed
        doc["changes"][change_id] = row
        _save(root, doc)
    return {"ok": True, "change": _public(row), "already": False}


def undo_merge(change_id: str, *, state: Path | str | None = None,
               repo: Path | None = None,
               now: float | None = None) -> dict:
    """Undo a merge within 7 days while the file still matches the merge."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        row = doc["changes"].get(str(change_id or ""))
        if not isinstance(row, dict):
            raise WorkError("change not found", "not_found")
        if row.get("status") != "merged":
            raise WorkError("change is not merged", "bad_state")
        merged_at = float(row.get("merged_at") or 0)
        if now - merged_at > UNDO_WINDOW_SEC:
            raise WorkError("undo window expired", "undo_expired")
        base = Path(row.get("workspace_root") or (Path(repo) if repo else REPO))
        path = (base / row["target"]).resolve()
        if not path.is_relative_to(base.resolve()):
            raise WorkError("target escaped the workspace", "outside_workspace")
        current, existed = _read_target(path)
        if existed and _digest(current) != row.get("new_digest"):
            raise WorkError("file changed after merge; refusing to overwrite",
                            "file_changed")
        backup = _backup_path(root, row["id"])
        if row.get("old_existed"):
            try:
                old = backup.read_text(encoding="utf-8")
            except OSError:
                raise WorkError("backup is missing", "io_error")
            mode = 0o644
            try:
                mode = path.stat().st_mode & 0o777
            except OSError:
                mode = 0o644
            _atomic_write(path, old.encode("utf-8"), mode)
        else:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                raise WorkError("target could not be removed", "io_error")
        row["status"] = "undone"
        row["undone_at"] = now
        row["updated"] = now
        doc["changes"][change_id] = row
        _save(root, doc)
    return {"ok": True, "change": _public(row)}


def list_changes(*, status: str | None = None, emp_id: str | None = None,
                 state: Path | str | None = None,
                 repo: Path | None = None, limit: int = 50) -> dict:
    if status is not None and status not in STATUSES:
        raise WorkError("unknown status", "bad_status")
    root = _state_dir(repo, state)
    rows = list(_load(root)["changes"].values())
    if status is not None:
        rows = [r for r in rows if r.get("status") == status]
    if emp_id is not None:
        rows = [r for r in rows if r.get("employee_id") == str(emp_id)]
    rows.sort(key=lambda r: -float(r.get("updated") or 0))
    cap = max(1, min(int(limit or 50), 200))
    out = [_public(r) for r in rows[:cap]]
    return {"changes": out, "count": len(rows), "truncated": len(rows) > cap}


def workspace_diff(change_id: str, *, state: Path | str | None = None,
                   repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    row = _load(root)["changes"].get(str(change_id or ""))
    if not isinstance(row, dict):
        raise WorkError("change not found", "not_found")
    return {"ok": True, "id": row["id"], "target": row["target"],
            "diff": row.get("diff", ""), "stats": row.get("stats", {}),
            "status": row.get("status")}
