"""Compaction upgrade helpers (SSOT Phase C E-NOCA-7).

Adds a five-section informational handoff, a local 0600 archive with paged
recall, and safe downgrade of old screenshot payloads. A handoff is never an
authority: it cannot grant permissions or change approval state. All helpers
are deterministic/no-network and keep source ASCII-clean.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

HANDOFF_SECTIONS = ("goal", "constraints", "progress", "evidence",
                    "open_questions")
MAX_SECTION_CHARS = 500
MAX_HANDOFF_CHARS = 2500
ARCHIVE_FILE = "compaction_archive.jsonl"
RECALL_PAGE_SIZE = 10
RECALL_MAX_PAGE = 50
MAX_ARCHIVE_ITEMS = 2000
IMAGE_MARKERS = ("data:image/", "base64,", "[image]", "image_url")


class CompactionUpgradeError(ValueError):
    pass


def _items(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.splitlines()
    elif isinstance(value, (list, tuple)):
        raw = [str(v) for v in value]
    else:
        raw = [str(value)]
    out: list[str] = []
    for line in raw:
        s = " ".join(str(line).split())
        if s:
            out.append(s[:MAX_SECTION_CHARS])
    return out


def build_handoff(*, goal: object = "", constraints=None, progress=None,
                  evidence=None, open_questions=None,
                  screenshot_notes=None) -> dict:
    sections = {
        "goal": _items(goal),
        "constraints": _items(constraints),
        "progress": _items(progress),
        "evidence": _items(evidence),
        "open_questions": _items(open_questions),
        "screenshot_notes": _items(screenshot_notes),
    }
    lines = []
    for key in HANDOFF_SECTIONS:
        lines.append("## " + key)
        vals = sections[key]
        lines.extend(("- " + v) for v in vals) if vals else lines.append("- (none)")
    if sections["screenshot_notes"]:
        lines.append("## screenshot_notes")
        lines.extend("- " + v for v in sections["screenshot_notes"])
    text = "\n".join(lines)
    if len(text) > MAX_HANDOFF_CHARS:
        text = text[:MAX_HANDOFF_CHARS - 1] + "\u2026"
    return {"ok": True, "sections": sections, "text": text,
            "authority": "none", "can_change_permissions": False,
            "can_approve": False}


def archive_messages(messages: list[dict], state_dir,
                     *, name: str = ARCHIVE_FILE,
                     now: float | None = None) -> dict:
    if not isinstance(messages, list):
        raise CompactionUpgradeError("messages must be a list")
    if not isinstance(name, str) or not name or "/" in name or "\\" in name \
            or name.startswith("."):
        raise CompactionUpgradeError("bad archive name")
    base = Path(state_dir)
    base.mkdir(parents=True, exist_ok=True)
    path = base / name
    stamp = time.time() if now is None else float(now)
    rows = []
    for i, m in enumerate(messages[-MAX_ARCHIVE_ITEMS:]):
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False, sort_keys=True)
        rows.append({"seq": i, "at": stamp, "role": str(m.get("role") or ""),
                     "content": content[:20000]})
    data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return {"ok": True, "archived": len(rows), "file": name,
            "bytes": len(data.encode("utf-8"))}


def recall_page(path, *, page: int = 0, page_size: int = RECALL_PAGE_SIZE) -> dict:
    try:
        page = int(page)
        page_size = int(page_size)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_page", "items": [], "total": 0}
    if page < 0 or not 1 <= page_size <= RECALL_MAX_PAGE:
        return {"ok": False, "error": "bad_page", "items": [], "total": 0}
    p = Path(path)
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        return {"ok": False, "error": "archive_not_found", "items": [],
                "total": 0}
    rows = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    total = len(rows)
    pages = (total + page_size - 1) // page_size if total else 0
    start = page * page_size
    return {"ok": True, "page": page, "page_size": page_size, "pages": pages,
            "total": total, "items": rows[start:start + page_size],
            "has_more": start + page_size < total}


def _message_has_old_image(msg: object) -> bool:
    if not isinstance(msg, dict):
        return False
    content = msg.get("content")
    if isinstance(content, str):
        low = content.lower()
        return any(mark in low for mark in IMAGE_MARKERS) \
            or len(content) > 20000
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            ptype = str(part.get("type") or "").lower()
            if "image" in ptype:
                return True
            s = str(part).lower()
            if any(mark in s for mark in IMAGE_MARKERS):
                return True
    return False


def downgrade_old_screenshots(messages: list[dict], *,
                              keep_newest: int = 2) -> tuple[list[dict], int]:
    """Replace image/large payloads outside the newest N rows with text notes."""
    if not isinstance(messages, list):
        raise CompactionUpgradeError("messages must be a list")
    keep = max(0, int(keep_newest))
    cut = max(0, len(messages) - keep)
    out: list[dict] = []
    changed = 0
    for i, m in enumerate(messages):
        if i < cut and _message_has_old_image(m):
            out.append({"role": m.get("role", "user"),
                        "content": "[old screenshot omitted]"})
            changed += 1
        else:
            out.append(m)
    return out, changed
