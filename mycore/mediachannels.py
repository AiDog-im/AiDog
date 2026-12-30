"""mycore.mediachannels — media attachments and bonded phone channels.

Contracts:
  * Attachment validation: image/video 10 MB, audio 10 MB, other files
    20 MB; kinds come from MIME or extension; oversized or malformed entries
    are refused with stable codes. ``normalize_inbound`` accepts pure images,
    image+text mixed messages and arbitrary file/audio/video attachments.
  * Large text files are read in bounded chunks by ``segment_text`` /
    ``read_text_file`` (root-contained).
  * Bound-owner channels: only a bound owner may receive or send media
    through ``deliver_phone`` / ``check_sender``. Unbound messages get one
    generic private-assistant reply that never reveals system information.
    Long replies are split into ordered, lossless chunks
    (``chunk_reply``: joining the chunks equals the original text).
  * Multiple devices on the same account coexist without kicking each other
    (``register_device`` / ``account_devices`` / ``disconnect_device``).
  * Background results can be pushed through the same bound channel once
    (``push_background`` reuses the task journal's one-time delivery).
  * Video understanding frames/audio transcription need FFmpeg; probe checks
    the system binary first, then an optional bundled path, and reports an
    honest explanation when unavailable.
  * Conversation image navigation wraps left/right with counts.

State: ``<state>/mediachannels/mediachannels.json`` (0600 atomic) for
bindings and device registrations. Stdlib only. English source.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "mediachannels"
FILE_NAME = "mediachannels.json"

MB = 1024 * 1024
LIMITS = {"image": 10 * MB, "video": 10 * MB, "audio": 10 * MB,
          "file": 20 * MB}
KINDS = tuple(LIMITS)
MAX_DEVICES = 8
MAX_ATTACHMENTS = 12
MAX_TEXT_CHUNK = 4000
MAX_TEXT_FILE = 5 * MB
MAX_NAME = 200

EXT_KINDS = {
    "image": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"),
    "video": (".mp4", ".mov", ".mkv", ".webm", ".avi"),
    "audio": (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"),
}

GUEST_REPLY = ("This assistant is private. Please ask the owner for access.")

_LOCK = threading.RLock()


class MediaError(RuntimeError):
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


def _load(root: Path) -> dict:
    path = root / FILE_NAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"version": 1, "bindings": {}, "devices": {}}
    if not isinstance(doc, dict):
        return {"version": 1, "bindings": {}, "devices": {}}
    doc.setdefault("bindings", {})
    doc.setdefault("devices", {})
    return doc


def _save(root: Path, doc: dict) -> None:
    _atomic_write(_private(root) / FILE_NAME,
                  json.dumps(doc, ensure_ascii=True, sort_keys=True,
                             indent=1).encode("utf-8"))


# --------------------------------------------------------- attachments -----

def classify_attachment(name: str, mime: str = "") -> str:
    low = str(name or "").lower()
    m = str(mime or "").lower()
    if m.startswith("image/") or low.endswith(EXT_KINDS["image"]):
        return "image"
    if m.startswith("video/") or low.endswith(EXT_KINDS["video"]):
        return "video"
    if m.startswith("audio/") or low.endswith(EXT_KINDS["audio"]):
        return "audio"
    return "file"


def validate_attachment(name: str, size, mime: str = "") -> dict:
    clean = str(name or "").strip()
    if not clean or len(clean) > MAX_NAME:
        raise MediaError("attachment name must be 1..200 characters",
                         "bad_attachment")
    if "/" in clean or "\\" in clean or clean in (".", ".."):
        raise MediaError("attachment name must be a plain file name",
                         "bad_attachment")
    if isinstance(size, bool):
        raise MediaError("size must be a number", "bad_attachment")
    try:
        n = int(size)
    except (TypeError, ValueError):
        raise MediaError("size must be a number", "bad_attachment")
    if n < 0:
        raise MediaError("size must be non-negative", "bad_attachment")
    kind = classify_attachment(clean, mime)
    limit = LIMITS[kind]
    if n > limit:
        raise MediaError(f"{kind} exceeds {limit // MB} MB", "too_large")
    ctype = str(mime or "").strip() or (
        mimetypes.guess_type(clean)[0] or "application/octet-stream")
    card = {"kind": kind, "name": clean, "size": n, "mime": ctype[:120],
            "limit_bytes": limit}
    return {"kind": kind, "name": clean, "size": n, "mime": ctype[:120],
            "limit_bytes": limit, "card": card}


def normalize_inbound(payload: dict, *,
                      drag: bool = False) -> dict:
    """Normalize one inbound message: pure image, mixed text+image, files."""
    if not isinstance(payload, dict):
        raise MediaError("payload must be an object", "bad_payload")
    text = str(payload.get("text") or "")
    if len(text) > 20000:
        raise MediaError("text too long", "too_long")
    raw_items = []
    for field in ("images", "videos", "audios", "files",
                  "attachments"):
        block = payload.get(field)
        if block is None:
            continue
        if not isinstance(block, (list, tuple)):
            raise MediaError("attachment list required", "bad_payload")
        raw_items.extend((field, item) for item in block)
    if len(raw_items) > MAX_ATTACHMENTS:
        raise MediaError("too many attachments", "too_many")
    attachments: list[dict] = []
    for field, item in raw_items:
        if isinstance(item, dict):
            name = item.get("name")
            size = item.get("size", 0)
            mime = item.get("mime", "")
        else:
            name = Path(str(item)).name
            size = payload.get("size", 0)
            mime = ""
        checked = validate_attachment(name, size, mime)
        kind = checked["kind"]
        forced = {"images": "image", "videos": "video",
                  "audios": "audio"}.get(field)
        if forced and kind != forced:
            raise MediaError("attachment kind does not match field",
                             "bad_attachment")
        attachments.append(checked)
    kinds = {a["kind"] for a in attachments}
    has_image = "image" in kinds
    has_other = bool(kinds - {"image"})
    return {"ok": True, "text": text,
            "attachments": attachments,
            "attachment_count": len(attachments),
            "has_image": has_image, "has_text": bool(text.strip()),
            "mixed": bool(text.strip()) and has_image,
            "image_only": has_image and not text.strip() and not has_other,
            "pasted_or_dragged": bool(drag),
            "cards": [a["card"] for a in attachments]}


def attachment_card(attachment: dict) -> dict:
    if not isinstance(attachment, dict):
        raise MediaError("attachment must be an object", "bad_attachment")
    return validate_attachment(attachment.get("name"),
                               attachment.get("size", 0),
                               attachment.get("mime", ""))["card"]


def image_nav(images, index: int = 0, action: str = "next") -> dict:
    items = list(images or [])
    total = len(items)
    if not total:
        return {"ok": True, "total": 0, "index": 0, "current": None,
                "action": action}
    try:
        idx = int(index)
    except (TypeError, ValueError):
        idx = 0
    idx = max(0, min(total - 1, idx))
    if action == "next":
        idx = (idx + 1) % total
    elif action == "prev":
        idx = (idx - 1) % total
    elif action != "goto":
        raise MediaError("action must be next, prev or goto", "bad_action")
    return {"ok": True, "total": total, "index": idx,
            "current": items[idx], "action": action}


# ---------------------------------------------------- large text chunks ----

def segment_text(text: str, *, offset: int = 0, chunk: int = MAX_TEXT_CHUNK
                 ) -> dict:
    body = str(text or "")
    try:
        start = max(0, int(offset or 0))
        cap = max(1, min(int(chunk or MAX_TEXT_CHUNK), MAX_TEXT_CHUNK))
    except (TypeError, ValueError):
        raise MediaError("offset and chunk must be numbers", "bad_chunk")
    total = len(body)
    piece = body[start:start + cap]
    end = start + len(piece)
    return {"ok": True, "chunk": piece, "offset": start, "next_offset": end,
            "total_chars": total, "done": end >= total,
            "truncated": end < total}


def read_text_file(path: str | Path, root: str | Path, *,
                   offset: int = 0, chunk: int = MAX_TEXT_CHUNK) -> dict:
    base = Path(root).resolve()
    target = Path(path)
    if not target.is_absolute():
        target = base / target
    target = target.resolve()
    if not target.is_relative_to(base):
        raise MediaError("path escapes the allowed root", "outside_root")
    try:
        size = target.stat().st_size
    except OSError:
        raise MediaError("file not found", "not_found")
    if size > MAX_TEXT_FILE:
        raise MediaError("text file too large", "too_large")
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise MediaError("file is not utf-8 text", "not_text")
    out = segment_text(text, offset=offset, chunk=chunk)
    out["name"] = target.name
    out["bytes"] = size
    return out


# -------------------------------------------------- owner bindings/guests --

def guest_reply() -> str:
    return GUEST_REPLY


def bind_owner(channel: str, owner_id: str, *, state: Path | str | None = None,
               repo: Path | None = None, now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    chan = str(channel or "").strip().lower()
    owner = str(owner_id or "").strip()
    if not re.fullmatch(r"[a-z0-9_-]{1,24}", chan):
        raise MediaError("bad channel id", "bad_channel")
    if not owner or len(owner) > 80:
        raise MediaError("bad owner id", "bad_owner")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        doc["bindings"][chan] = {"owner_id": owner, "bound_at": now}
        _save(root, doc)
    return {"ok": True, "channel": chan, "owner_id": owner}


def unbind_owner(channel: str, *, state: Path | str | None = None,
                 repo: Path | None = None) -> dict:
    chan = str(channel or "").strip().lower()
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        if chan not in doc["bindings"]:
            raise MediaError("channel is not bound", "not_bound")
        doc["bindings"].pop(chan)
        _save(root, doc)
    return {"ok": True, "channel": chan, "unbound": True}


def bindings(*, state: Path | str | None = None,
             repo: Path | None = None) -> dict:
    root = _state_dir(repo, state)
    doc = _load(root)
    rows = [{"channel": ch, "owner_id": row.get("owner_id"),
             "bound_at": row.get("bound_at")}
            for ch, row in sorted(doc["bindings"].items())
            if isinstance(row, dict)]
    return {"ok": True, "bindings": rows, "count": len(rows)}


def check_sender(channel: str, sender_id: str, *,
                 state: Path | str | None = None,
                 repo: Path | None = None) -> dict:
    """Only the bound owner passes; anyone else gets a generic reply only."""
    chan = str(channel or "").strip().lower()
    root = _state_dir(repo, state)
    doc = _load(root)
    row = doc["bindings"].get(chan)
    if not isinstance(row, dict) or not row.get("owner_id"):
        return {"ok": True, "allowed": False, "bound": False, "guest": True,
                "reply": guest_reply()}
    allowed = str(sender_id or "") == str(row.get("owner_id"))
    return {"ok": True, "allowed": allowed, "bound": True,
            "guest": not allowed,
            "reply": "" if allowed else guest_reply()}


# ------------------------------------------------------ reply chunking -----

def chunk_reply(text: str, *, limit: int = MAX_TEXT_CHUNK) -> list[str]:
    """Split text into ordered lossless chunks of at most ``limit`` chars."""
    body = str(text or "")
    if not body:
        return []
    try:
        cap = max(1, min(int(limit or MAX_TEXT_CHUNK), MAX_TEXT_CHUNK))
    except (TypeError, ValueError):
        raise MediaError("limit must be a number", "bad_chunk")
    chunks: list[str] = []
    rest = body
    while len(rest) > cap:
        cut = rest.rfind("\n", 0, cap + 1)
        if cut <= 0:
            cut = rest.rfind(" ", 0, cap + 1)
        if cut <= 0:
            cut = cap
        else:
            cut += 1
        chunks.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        chunks.append(rest)
    return chunks


def deliver_phone(channel: str, recipient: str, text: str, *,
                  attachments=(), sender=None, limit: int = MAX_TEXT_CHUNK,
                  state: Path | str | None = None,
                  repo: Path | None = None) -> dict:
    """Send text (chunked, ordered) + attachments to the bound owner only."""
    chan = str(channel or "").strip().lower()
    root = _state_dir(repo, state)
    doc = _load(root)
    row = doc["bindings"].get(chan)
    if not isinstance(row, dict):
        raise MediaError("channel is not bound to an owner", "not_bound")
    if str(recipient or "") != str(row.get("owner_id")):
        raise MediaError("recipient is not the bound owner",
                         "not_bound_owner")
    checked = []
    for item in list(attachments or [])[:MAX_ATTACHMENTS]:
        if not isinstance(item, dict):
            raise MediaError("attachment must be an object", "bad_attachment")
        checked.append(validate_attachment(item.get("name"),
                                           item.get("size", 0),
                                           item.get("mime", "")))
    if len(list(attachments or [])) > MAX_ATTACHMENTS:
        raise MediaError("too many attachments", "too_many")
    chunks = chunk_reply(text, limit=limit)
    payloads: list[dict] = []
    total = len(chunks)
    for i, piece in enumerate(chunks):
        payloads.append({"kind": "text", "index": i + 1, "total": total,
                         "text": piece})
    for card in checked:
        payloads.append({"kind": "attachment",
                         "attachment": card["card"]})
    sent = 0
    if callable(sender):
        for item in payloads:
            try:
                accepted = bool(sender(item))
            except Exception:  # noqa: BLE001
                accepted = False
            if not accepted:
                return {"ok": False, "error": "send_failed",
                        "sent": sent, "total": len(payloads),
                        "chunks": total}
            sent += 1
    return {"ok": True, "chunks": total, "attachments": len(checked),
            "sent": sent, "ordered": True,
            "payloads": payloads}


def push_background(channel: str, sender, *, state: Path | str | None = None,
                    repo: Path | None = None, limit: int = MAX_TEXT_CHUNK,
                    now: float | None = None) -> dict:
    """Push completed background results once through the bound channel."""
    from mycore import taskjournal as tj
    root = _state_dir(repo, state)
    doc = _load(root)
    row = doc["bindings"].get(str(channel or "").strip().lower())
    if not isinstance(row, dict):
        raise MediaError("channel is not bound to an owner", "not_bound")
    owner = str(row.get("owner_id") or "")
    sent_texts: list[str] = []

    def deliver_one(text: str) -> bool:
        res = deliver_phone(channel, owner, text, sender=sender,
                            limit=limit, state=state, repo=repo)
        if res.get("ok"):
            sent_texts.extend(p["text"] for p in res["payloads"]
                              if p.get("kind") == "text")
            return True
        return False

    out = tj.deliver_results(deliver_one, state=state, repo=repo, now=now)
    return {"ok": True, "delivered": out["delivered"],
            "failed": out["failed"], "texts": sent_texts}


# --------------------------------------------------- multi-device session --

def register_device(channel: str, account: str, device_id: str, *,
                    state: Path | str | None = None,
                    repo: Path | None = None,
                    now: float | None = None) -> dict:
    """Register one device; other devices on the account are never kicked."""
    now = float(now if now is not None else time.time())
    key = f"{str(channel or '').strip().lower()}:{str(account or '').strip()}"
    dev = str(device_id or "").strip()
    if not key.split(":")[0] or not key.split(":")[1] or not dev \
            or len(dev) > 80:
        raise MediaError("channel, account and device_id are required",
                         "bad_device")
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        devices = doc["devices"].setdefault(key, {})
        if dev not in devices and len(devices) >= MAX_DEVICES:
            raise MediaError("too many devices on this account",
                             "too_many_devices")
        devices[dev] = {"since": now}
        _save(root, doc)
    return {"ok": True, "channel": key.split(":", 1)[0],
            "account": key.split(":", 1)[1], "device_id": dev,
            "devices": sorted(devices.keys()), "count": len(devices)}


def disconnect_device(channel: str, account: str, device_id: str, *,
                      state: Path | str | None = None,
                      repo: Path | None = None) -> dict:
    key = f"{str(channel or '').strip().lower()}:{str(account or '').strip()}"
    dev = str(device_id or "").strip()
    root = _state_dir(repo, state)
    with _LOCK:
        doc = _load(root)
        devices = doc["devices"].get(key) or {}
        if dev not in devices:
            raise MediaError("device not registered", "not_found")
        devices.pop(dev)
        doc["devices"][key] = devices
        _save(root, doc)
    return {"ok": True, "device_id": dev,
            "devices": sorted(devices.keys()), "count": len(devices)}


def account_devices(channel: str, account: str, *,
                    state: Path | str | None = None,
                    repo: Path | None = None) -> dict:
    key = f"{str(channel or '').strip().lower()}:{str(account or '').strip()}"
    root = _state_dir(repo, state)
    doc = _load(root)
    devices = sorted((doc["devices"].get(key) or {}).keys())
    return {"ok": True, "channel": key.split(":", 1)[0],
            "account": key.split(":", 1)[1], "devices": devices,
            "count": len(devices),
            "targets": list(devices)}


# ------------------------------------------------------- video / ffmpeg ----

def ffmpeg_probe(*, system_find=None, bundled_path: str | Path | None = None
                 ) -> dict:
    finder = system_find if callable(system_find) else shutil.which
    try:
        system = finder("ffmpeg")
    except Exception:  # noqa: BLE001
        system = None
    if system:
        return {"available": True, "source": "system", "path": str(system)}
    if bundled_path:
        bp = Path(str(bundled_path))
        if bp.is_file():
            return {"available": True, "source": "bundled", "path": str(bp)}
    return {"available": False, "source": "none", "path": ""}


def video_plan(path: str | Path, *, system_find=None,
               bundled_path: str | Path | None = None) -> dict:
    probe = ffmpeg_probe(system_find=system_find,
                         bundled_path=bundled_path)
    p = Path(str(path))
    try:
        size = p.stat().st_size if p.exists() else 0
    except OSError:
        size = 0
    if not probe["available"]:
        return {"ok": True, "available": False, "source": "none",
                "file": p.name, "bytes": size, "steps": [],
                "explanation": ("FFmpeg is not available; video frames and "
                                "audio transcription are unavailable.")}
    return {"ok": True, "available": True, "source": probe["source"],
            "file": p.name, "bytes": size,
            "steps": ["extract_audio", "transcribe_audio",
                      "extract_frames"], "explanation": ""}
