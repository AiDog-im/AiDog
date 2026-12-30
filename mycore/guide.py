"""mycore.guide — Guide highlight mode: mark a target without clicking.

Guide draws an outline or a ring around something on the actual screen so a
person can see where to look or click. It never clicks, types, focuses a
window or moves the pointer: the Desktop overlay window is transparent and
click-through, and this module only writes one short-lived state event.

State lives at ``<state>/computer/guide.json`` (atomic replace). One active
highlight at a time; TTL defaults to 6 seconds and is clamped to 2..30.
Normalized boxes and points are fractions of the screen image (0..1), so the
Desktop overlay does not need to know the capture resolution. Pixel helpers
read the image size from the newest screenshot and convert; no file is
uploaded and nothing is downloaded.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from lib import profile_paths as pp

REPO = Path(__file__).resolve().parent.parent
STATE_FILE = "guide.json"
DEFAULT_TTL = 6.0
MIN_TTL = 2.0
MAX_TTL = 30.0
MAX_LABEL = 80
MAX_TEXT = 200
MAX_ANNOTATIONS = 12


class GuideError(Exception):
    """A refusal shown verbatim to the caller (bad box, no text, no OCR)."""


def _state_path(state_dir: str | Path | None = None) -> Path:
    base = Path(state_dir) if state_dir is not None else pp.state_dir(REPO)
    return base / "computer" / STATE_FILE


def _ttl(raw: object) -> float:
    if raw is None or raw == "":
        value = DEFAULT_TTL
    else:
        if isinstance(raw, bool):
            raise GuideError("ttl must be a number of seconds")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise GuideError("ttl must be a number of seconds") from None
    if not math.isfinite(value):
        raise GuideError("ttl must be a finite number of seconds")
    return max(MIN_TTL, min(MAX_TTL, value))


def _label(raw: object) -> str:
    text = " ".join(str(raw or "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    return text[:MAX_LABEL]


def _plain_text(raw: object) -> str:
    if not isinstance(raw, str):
        raise GuideError("text must be a string")
    text = " ".join(raw.split())
    if not text:
        raise GuideError("text must not be empty")
    if len(text) > MAX_TEXT:
        raise GuideError(f"text must be at most {MAX_TEXT} characters")
    return text


def _num(raw: object, label: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise GuideError(f"{label} must be a number")
    value = float(raw)
    if not math.isfinite(value):
        raise GuideError(f"{label} must be finite")
    return value


def _norm_box(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise GuideError("box must be an object with x, y, w, h")
    x = _num(raw.get("x"), "x")
    y = _num(raw.get("y"), "y")
    w = _num(raw.get("w"), "w")
    h = _num(raw.get("h"), "h")
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise GuideError("box x and y must be within 0..1")
    if not (0.0 < w <= 1.0 and 0.0 < h <= 1.0):
        raise GuideError("box w and h must be within 0..1")
    if x + w > 1.000001 or y + h > 1.000001:
        raise GuideError("box must stay inside the screen (x+w, y+h <= 1)")
    w = min(w, 1.0 - x)
    h = min(h, 1.0 - y)
    return {"x": round(x, 6), "y": round(y, 6),
            "w": round(w, 6), "h": round(h, 6)}


def _norm_point(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise GuideError("point must be an object with x, y")
    x = _num(raw.get("x"), "x")
    y = _num(raw.get("y"), "y")
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise GuideError("point x and y must be within 0..1")
    return {"x": round(x, 6), "y": round(y, 6)}


def _write_event(event: dict, *, state_dir: str | Path | None = None) -> dict:
    path = _state_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(event, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, path)
    return event


def _build_event(kind: str, *, box: dict | None = None,
                 point: dict | None = None, label: str = "",
                 ttl: float = DEFAULT_TTL, source: str = "api",
                 text: str | None = None,
                 now: float | None = None) -> dict:
    stamp = time.time() if now is None else float(now)
    ttl_v = _ttl(ttl)
    event: dict = {
        "id": f"g-{int(stamp * 1000)}-{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "label": _label(label),
        "ttl": ttl_v,
        "created": round(stamp, 3),
        "expires": round(stamp + ttl_v, 3),
        "source": str(source or "api")[:24],
    }
    if kind == "box":
        event["box"] = box
    else:
        event["point"] = point
    if text is not None:
        event["text"] = text
    return event


def show_normalized(kind: str, value: object, *, label: object = "",
                    ttl: object = DEFAULT_TTL, source: str = "api",
                    text: object = None, now: float | None = None,
                    state_dir: str | Path | None = None) -> dict:
    """Write one normalized highlight ('box' or 'point') and return it."""
    k = str(kind or "").strip().lower()
    if k == "box":
        event = _build_event("box", box=_norm_box(value), label=str(label or ""),
                             ttl=_ttl(ttl), source=source,
                             text=(str(text) if text is not None else None),
                             now=now)
    elif k == "point":
        event = _build_event("point", point=_norm_point(value),
                             label=str(label or ""), ttl=_ttl(ttl),
                             source=source,
                             text=(str(text) if text is not None else None),
                             now=now)
    else:
        raise GuideError("kind must be box or point")
    return _write_event(event, state_dir=state_dir)


def png_size(path: str | Path) -> tuple[int, int]:
    """Read PNG width/height from the IHDR chunk (first 24 bytes)."""
    p = Path(path)
    try:
        head = p.read_bytes()[:24]
    except OSError:
        raise GuideError("screenshot image could not be read") from None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise GuideError("screenshot is not a PNG image")
    w = int.from_bytes(head[16:20], "big")
    h = int.from_bytes(head[20:24], "big")
    if w <= 0 or h <= 0:
        raise GuideError("screenshot image has no usable size")
    return w, h


def image_size(path: str | Path) -> tuple[int, int]:
    """PNG or JPEG width/height. JPEG lets the optional fast backend feed
    screenshots without a conversion pass."""
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError:
        raise GuideError("screenshot image could not be read") from None
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return png_size(p)
    if raw.startswith(b"\xff\xd8"):
        i, n = 2, len(raw)
        while i + 4 <= n:
            if raw[i] != 0xFF:
                i += 1
                continue
            marker = raw[i + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seg_len = int.from_bytes(raw[i + 2:i + 4], "big")
            if seg_len < 2:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 9 > n:
                    break
                h = int.from_bytes(raw[i + 5:i + 7], "big")
                w = int.from_bytes(raw[i + 7:i + 9], "big")
                if w > 0 and h > 0:
                    return w, h
                break
            i += 2 + seg_len
        raise GuideError("screenshot is not a valid JPEG image")
    raise GuideError("screenshot is not a PNG or JPEG image")


def _shot_file(name: object = None) -> Path:
    from . import desktop_input as di
    if name is not None and str(name).strip():
        try:
            return di.resolve_shot(name)
        except di.InputError as e:
            raise GuideError(str(e)) from None
    found = di.latest_shot()
    if found is None:
        raise GuideError("no screenshot yet — take a screenshot first")
    return found


def _px_box(x: object, y: object, w: object, h: object,
            iw: int, ih: int) -> dict:
    xv = _num(x, "x")
    yv = _num(y, "y")
    wv = _num(w, "w")
    hv = _num(h, "h")
    if xv < 0 or yv < 0:
        raise GuideError("box x and y must be >= 0")
    if wv <= 0 or hv <= 0:
        raise GuideError("box w and h must be > 0")
    x2 = min(xv + wv, float(iw))
    y2 = min(yv + hv, float(ih))
    if xv >= iw or yv >= ih or x2 - xv <= 0 or y2 - yv <= 0:
        raise GuideError("box must lie inside the screenshot")
    return {"x": xv / iw, "y": yv / ih,
            "w": (x2 - xv) / iw, "h": (y2 - yv) / ih}


def _px_point(x: object, y: object, iw: int, ih: int) -> dict:
    xv = _num(x, "x")
    yv = _num(y, "y")
    if not (0 <= xv <= iw and 0 <= yv <= ih):
        raise GuideError("point must lie inside the screenshot")
    return {"x": xv / iw, "y": yv / ih}


def show_box_px(x: object, y: object, w: object, h: object, *,
                label: object = "", ttl: object = DEFAULT_TTL,
                source: str = "api", name: object = None,
                now: float | None = None,
                state_dir: str | Path | None = None) -> dict:
    """Highlight a pixel box relative to the newest (or named) screenshot."""
    img = _shot_file(name)
    iw, ih = image_size(img)
    box = _px_box(x, y, w, h, iw, ih)
    return show_normalized("box", box, label=str(label or ""), ttl=ttl,
                           source=source, now=now, state_dir=state_dir)


def show_point_px(x: object, y: object, *, label: object = "",
                  ttl: object = DEFAULT_TTL, source: str = "api",
                  name: object = None, now: float | None = None,
                  state_dir: str | Path | None = None) -> dict:
    """Highlight a pixel point relative to the newest (or named) screenshot."""
    img = _shot_file(name)
    iw, ih = image_size(img)
    point = _px_point(x, y, iw, ih)
    return show_normalized("point", point, label=str(label or ""), ttl=ttl,
                           source=source, now=now, state_dir=state_dir)


def annotate(items: object, *, ttl: object = DEFAULT_TTL,
             source: str = "api", now: float | None = None,
             state_dir: str | Path | None = None) -> dict:
    """Write a numbered set of normalized boxes (up to 12) to the overlay."""
    if not isinstance(items, list) or not (1 <= len(items) <= MAX_ANNOTATIONS):
        raise GuideError(f"items must be a list of 1..{MAX_ANNOTATIONS} annotations")
    clean = []
    for i, raw in enumerate(items):
        if not isinstance(raw, dict):
            raise GuideError("each annotation must be an object with box")
        clean.append({"box": _norm_box(raw.get("box")),
                      "label": _label(raw.get("label"))[:48],
                      "number": i + 1})
    stamp = time.time() if now is None else float(now)
    ttl_v = _ttl(ttl)
    event = {"id": f"g-{int(stamp * 1000)}-{uuid.uuid4().hex[:8]}",
             "kind": "annotations", "items": clean,
             "ttl": ttl_v, "created": round(stamp, 3),
             "expires": round(stamp + ttl_v, 3),
             "source": str(source or "api")[:24]}
    return _write_event(event, state_dir=state_dir)


def active(now: float | None = None,
           state_dir: str | Path | None = None) -> dict | None:
    """The current unexpired highlight event, or None."""
    path = _state_path(state_dir)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    stamp = time.time() if now is None else float(now)
    try:
        expires = float(doc.get("expires") or 0)
    except (TypeError, ValueError):
        return None
    if expires <= stamp:
        return None
    if doc.get("kind") not in ("box", "point", "annotations") or not doc.get("id"):
        return None
    if doc.get("kind") == "annotations":
        items = doc.get("items")
        if not isinstance(items, list) or not items or len(items) > MAX_ANNOTATIONS:
            return None
    return doc


def clear(*, state_dir: str | Path | None = None) -> dict:
    """Remove the active highlight if one is stored."""
    path = _state_path(state_dir)
    try:
        path.unlink()
        removed = True
    except FileNotFoundError:
        removed = False
    except OSError:
        removed = False
    return {"ok": True, "cleared": removed}


def _tsv_rows(tsv: object) -> list[list[dict]]:
    """Split tesseract TSV into lines of word boxes (order preserved)."""
    groups: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for raw in str(tsv or "").splitlines():
        cols = raw.split("\t")
        if len(cols) < 12:
            continue
        try:
            level = int(cols[0])
            page = int(cols[1])
            block = int(cols[2])
            par = int(cols[3])
            line = int(cols[4])
            left = int(cols[6])
            top = int(cols[7])
            width = int(cols[8])
            height = int(cols[9])
            conf = float(cols[10])
        except (TypeError, ValueError):
            continue
        text = cols[11].strip()
        if not text:
            continue
        if level not in (0, 5) and len(cols) >= 12 and cols[0] in (
                "1", "2", "3", "4"):
            # Non-word rows carry empty text; a non-empty one is malformed.
            continue
        if conf < 0:
            continue
        key = (page, block, par, line)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append({"text": text, "left": left, "top": top,
                            "width": width, "height": height})
    return [groups[k] for k in order]


def _union_box(words: list[dict], picked: list[int]) -> dict:
    sel = [words[i] for i in picked]
    left = min(w["left"] for w in sel)
    top = min(w["top"] for w in sel)
    right = max(w["left"] + w["width"] for w in sel)
    bottom = max(w["top"] + w["height"] for w in sel)
    return {"x": left, "y": top, "w": max(1, right - left),
            "h": max(1, bottom - top)}


def locate_text(tsv: object, phrase: object) -> dict | None:
    """Find a phrase in tesseract TSV output and return its pixel box.

    Words are grouped by tesseract's line id. The search accepts the spaced
    line text and the compact text (OCR often splits CJK characters or joins
    words). The returned box is the union of the matched words' boxes.
    """
    needle = " ".join(str(phrase or "").split())
    if not needle:
        return None
    compact_needle = re.sub(r"\s+", "", needle)
    if not compact_needle:
        return None
    for words in _tsv_rows(tsv):
        if not words:
            continue
        joined = " ".join(w["text"] for w in words)
        char_map: list[int] = []
        for i, w in enumerate(words):
            if i:
                char_map.append(i - 1)
            char_map.extend([i] * len(w["text"]))
        m = re.search(re.escape(needle), joined, re.IGNORECASE)
        if m and m.start() < len(char_map):
            first = char_map[m.start()]
            last = char_map[min(m.end() - 1, len(char_map) - 1)]
            picked = list(range(first, last + 1))
            return {"box": _union_box(words, picked),
                    "text": joined[m.start():m.end()]}
        compact_chars: list[str] = []
        comp_map: list[int] = []
        for i, w in enumerate(words):
            for ch in w["text"]:
                if not ch.isspace():
                    compact_chars.append(ch)
                    comp_map.append(i)
        compact = "".join(compact_chars)
        m2 = re.search(re.escape(compact_needle), compact, re.IGNORECASE)
        if m2 and comp_map:
            first = comp_map[m2.start()]
            last = comp_map[min(m2.end() - 1, len(comp_map) - 1)]
            picked = list(range(first, last + 1))
            return {"box": _union_box(words, picked),
                    "text": compact[m2.start():m2.end()]}
    return None


def _tesseract_exe(which=None) -> str:
    exe = (os.environ.get("AIDOG_TESSERACT") or "").strip() \
        or (which or shutil.which)("tesseract")
    if not exe:
        raise GuideError("OCR engine missing: install tesseract locally "
                         "(no download was attempted)")
    return exe


def highlight_text(text: object, *, name: object = None,
                   ttl: object = DEFAULT_TTL, label: object = None,
                   source: str = "api", now: float | None = None,
                   state_dir: str | Path | None = None,
                   which=None, runner=None) -> dict:
    """Locate a phrase with local OCR and highlight its words on screen."""
    phrase = _plain_text(text)
    from . import desktop_input as di
    from . import screensense as ss
    img = None
    if name is not None and str(name).strip():
        img = _shot_file(name)
    else:
        img = di.latest_shot()
        if img is None:
            try:
                shot = di.screenshot()
                img = Path(shot["path"])
            except di.InputError as e:
                raise GuideError(str(e)) from None
    iw, ih = image_size(img)
    exe = _tesseract_exe(which)
    lang = ss.pick_lang(ss._ocr_langs(exe, runner)) or "eng"
    rc, out, err = di._run([exe, str(img), "stdout", "-l", lang, "tsv"],
                           env=di._env(), runner=runner, timeout=30)
    if rc != 0:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise GuideError("OCR failed: " + str(msg[0])[:120])
    found = locate_text(out, phrase)
    if not found:
        raise GuideError(f'could not find "{phrase[:80]}" on screen')
    box_px = found["box"]
    box = _px_box(box_px["x"], box_px["y"], box_px["w"],
                  box_px["h"], iw, ih)
    label_text = label if label is not None else phrase
    event = _build_event("box", box=_norm_box(box),
                         label=str(label_text or phrase),
                         ttl=_ttl(ttl), source=source, text=phrase, now=now)
    return _write_event(event, state_dir=state_dir)
