"""Data inventory, clear-with-confirmation and uninstall guidance (SSOT E-BACKUP-1).

Provides a local-only manifest of what AiDog stores (names/sizes only, never
contents or secrets), backup coverage categories, a fail-closed clear action
that requires an exact confirmation phrase, and plain uninstall steps that
distinguish keeping user data from deleting it. Reuses the existing CKX backup
plane conceptually; no network and no raw file contents in responses.
"""
from __future__ import annotations

import shutil
from pathlib import Path

MAX_FILES = 500
CATEGORIES = (
    {"id": "memory", "label": "Memory and profile", "retention": "until deleted",
     "clearable": False, "backup": True, "patterns": ("memory", "SOUL.md", "profile")},
    {"id": "settings", "label": "Settings and preferences", "retention": "until changed",
     "clearable": False, "backup": True,
     "patterns": ("settings.json", "web/settings.json", "lang.json", "state/settings.json")},
    {"id": "keys_encrypted", "label": "Encrypted keys (CKX backup)",
     "retention": "until deleted", "clearable": False, "backup": True,
     "patterns": ("backups", "backup")},
    {"id": "tasks", "label": "Missions and checkpoints", "retention": "history cap",
     "clearable": False, "backup": True,
     "patterns": ("missions.json", "missions", "checkpoints", "mission-*.json")},
    {"id": "devices", "label": "Device registry and policies", "retention": "until deleted",
     "clearable": False, "backup": True, "patterns": ("devices", "devices.json")},
    {"id": "audit", "label": "Audit and approval records", "retention": "bounded tail",
     "clearable": True, "backup": True,
     "patterns": ("audit", "controller_audit.json", "audit.jsonl", "broker.json")},
    {"id": "skills_extensions", "label": "Skills and extension config",
     "retention": "until uninstalled", "clearable": False, "backup": True,
     "patterns": ("skills", "extensions", "mcp")},
    {"id": "desktop_shots", "label": "Temporary desktop screenshots",
     "retention": "ring of 20", "clearable": True, "backup": False,
     "patterns": ("desktop/shots", "shots")},
    {"id": "cache", "label": "Temporary cache", "retention": "temporary",
     "clearable": True, "backup": False,
     "patterns": ("cache", "tmp", "console.log", "launch.log")},
)
CLEARABLE = frozenset(c["id"] for c in CATEGORIES if c["clearable"])
PROTECTED = frozenset(c["id"] for c in CATEGORIES
                      if c["id"] in ("memory", "keys_encrypted", "settings"))
CONFIRM_PREFIX = "CLEAR "


class DataLifecycleError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _matches(root: Path, patterns) -> list[Path]:
    hits: list[Path] = []
    seen: set[str] = set()
    for pat in patterns:
        for p in root.glob(pat):
            try:
                rel = str(p.relative_to(root))
            except ValueError:
                continue
            if rel in seen:
                continue
            seen.add(rel)
            hits.append(p)
    return hits


def _dir_size(p: Path, cap: int = MAX_FILES) -> tuple[int, int]:
    if not p.exists():
        return 0, 0
    if p.is_file():
        try:
            return 1, p.stat().st_size
        except OSError:
            return 0, 0
    count = 0
    total = 0
    for child in p.rglob("*"):
        if child.is_file():
            count += 1
            try:
                total += child.stat().st_size
            except OSError:
                pass
            if count >= cap:
                break
    return count, total


def inventory(state_dir) -> dict:
    root = Path(state_dir)
    rows = []
    total_bytes = 0
    for cat in CATEGORIES:
        files = 0
        size = 0
        names: list[str] = []
        for hit in _matches(root, cat["patterns"]):
            c, s = _dir_size(hit)
            files += c
            size += s
            try:
                names.append(str(hit.relative_to(root)))
            except ValueError:
                pass
        total_bytes += size
        rows.append({"id": cat["id"], "label": cat["label"],
                     "files": files, "bytes": size,
                     "retention": cat["retention"],
                     "clearable": cat["clearable"], "backup": cat["backup"],
                     "paths": sorted(names)[:20]})
    return {"ok": True, "root_kind": "state", "total_bytes": total_bytes,
            "categories": rows,
            "backup_manifest": [r["id"] for r in rows if r["backup"]],
            "clearable": sorted(CLEARABLE), "protected": sorted(PROTECTED),
            "uninstall": uninstall_guide()}


def clear_category(state_dir, category: str, *, confirm: str = "") -> dict:
    cat_id = str(category or "").strip().lower()
    if cat_id not in CLEARABLE:
        if cat_id in PROTECTED:
            raise DataLifecycleError("protected_category")
        raise DataLifecycleError("unknown_or_unsupported_category")
    expected = CONFIRM_PREFIX + cat_id
    if str(confirm or "").strip() != expected:
        raise DataLifecycleError("confirmation_required")
    root = Path(state_dir)
    cat = next(c for c in CATEGORIES if c["id"] == cat_id)
    removed_files = 0
    freed = 0
    for hit in _matches(root, cat["patterns"]):
        files, size = _dir_size(hit)
        if hit.is_dir():
            shutil.rmtree(hit, ignore_errors=True)
        else:
            try:
                hit.unlink()
            except OSError:
                continue
        removed_files += files
        freed += size
    return {"ok": True, "category": cat_id, "removed_files": removed_files,
            "freed_bytes": freed, "kept_other_categories": True,
            "backup_hint": "export a backup first if you may need this data again"}


def uninstall_guide() -> dict:
    return {"ok": True, "data_location": "state directory inside the AiDog folder",
            "choices": [
                {"id": "keep_data", "label": "Keep my data",
                 "detail": "Delete only the program; memory, settings and tasks remain for a later install."},
                {"id": "delete_data", "label": "Delete everything",
                 "detail": "Delete the program folder and the state directory, including memory and settings after an explicit confirmation."},
            ],
            "steps": [
                "Close AiDog and stop peripheral services.",
                "Export an encrypted backup if you want to keep data.",
                "Quit the desktop app and remove the app/program folder.",
                "For permanent deletion, remove the state directory after confirming.",
            ],
            "peripheral_stop_action": "stop_peripherals"}
