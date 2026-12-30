"""mycore.screensense — optional vision reading of a local screenshot.

Two engines, both optional and honest about absence:

* `ocr_auto` — local tesseract with the best installed language pack
  (chi_sim+eng when available, else eng/chi_sim). No download is attempted.
* `describe` — one bounded chat completion turn with the screenshot sent as
  a data-URL image block to the configured model endpoint. A non-multimodal
  endpoint answers with an HTTP 4xx, which becomes an honest sentence —
  never a fake description.

The screenshot base64 is never written to logs or state; the returned text
is the model's answer only.
"""
from __future__ import annotations

import base64
import os
import re
from pathlib import Path

SCREEN_Q = ("Describe what is on this computer screen in 2-4 short lines: "
            "the app or window, the main controls/buttons, any text the "
            "user needs, and anything that looks like an error or dialog. "
            "Do not guess. Answer in the same language the user writes in.")

OCR_SETS = ("chi_sim+eng", "eng+chi_sim", "chi_sim", "eng")


def _which(name: str):
    import shutil
    return shutil.which(name)


def _ocr_langs(exe: str, runner=None) -> list[str]:
    """Installed tesseract languages (empty when the query fails)."""
    from . import desktop_input as di
    try:
        rc, out, _ = di._run([exe, "--list-langs"], env=di._env(),
                             runner=runner, timeout=10)
    except Exception:  # noqa: BLE001
        return []
    if rc != 0:
        return []
    langs = []
    for line in str(out or "").splitlines():
        item = line.strip()
        if item and " " not in item and item != "List of available languages":
            langs.append(item)
    return langs


def pick_lang(installed: list[str]) -> str:
    """Best OCR language set from what is installed ("" when none)."""
    have = set(installed or [])
    for combo in OCR_SETS:
        parts = combo.split("+")
        if all(p in have for p in parts):
            return "+".join(p for p in parts)
    return ""


def ocr_auto(path=None, *, max_chars: int = 4000, which=None,
             runner=None) -> dict:
    """OCR with the best local language set. Honest InputError if absent."""
    from . import desktop_input as di
    exe = (os.environ.get("AIDOG_TESSERACT") or "").strip() \
        or (which or _which)("tesseract")
    if not exe:
        raise di.InputError("OCR engine missing: install tesseract locally "
                            "(no download was attempted)")
    lang = pick_lang(_ocr_langs(exe, runner)) or "eng"
    out = di.ocr(path, lang=lang, which=lambda _n: exe, runner=runner,
                 max_chars=max_chars)
    out["lang"] = lang
    return out


def _data_url(png: bytes) -> str:
    mime = "image/jpeg" if png.startswith(b"\xff\xd8") else "image/png"
    return f"data:{mime};base64," + base64.b64encode(png).decode("ascii")


def _plain(text: object) -> str:
    """Strip empty / 'None' answers; trim length."""
    body = str(text or "").strip()
    if body.lower() in ("none", "n/a", "-"):
        return ""
    return body[:2000]


def describe(path=None, *, question: str | None = None,
             client=None, cfg=None) -> dict:
    """One vision turn over a local screenshot. Honest refusal else.

    `client` is a ChatClient instance (tests pass a stub); when omitted the
    resolved model config builds one. A payload-class 4xx from a text-only
    endpoint is reported as `vision_rejected` with a plain sentence.
    """
    from . import desktop_input as di
    from . import model as model_mod
    if path is None:
        p = di.latest_shot()
        if p is None:
            raise di.InputError("no screenshot yet")
    else:
        p = Path(path)
        try:
            p = di.resolve_shot(p.name) if p.name.startswith("shot-") else p
        except di.InputError:
            pass
    if not p.is_file():
        raise di.InputError("screenshot not found")
    return describe_image(p.read_bytes(), question=question, client=client, cfg=cfg)


def describe_image(raw: bytes, *, question: str | None = None,
                   client=None, cfg=None) -> dict:
    """One explicit vision turn over in-memory image bytes (no disk write)."""
    from . import model as model_mod
    raw = bytes(raw or b"")
    if not raw:
        raise ValueError("empty image")
    if not (raw.startswith(b"\xff\xd8") or raw.startswith(b"\x89PNG\r\n\x1a\n")):
        raise ValueError("only JPEG or PNG images are accepted")
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("image is too large to send")
    q = str(question or "").strip()[:600] or (
        "Describe what is in this photo in 2-4 short lines. Answer in the "
        "same language the user writes in.")
    content = [{"type": "text", "text": q},
               {"type": "image_url", "image_url": {"url": _data_url(raw)}}]
    if client is None:
        from . import cli
        cfg = cfg or cli.resolve_model_config()
        client = model_mod.ChatClient(cfg, chat_key="console")
    try:
        doc = client.chat([{"role": "user", "content": content}], tools=None)
    except Exception as e:  # noqa: BLE001 — model errors are honest answers
        msg = str(e)
        code = getattr(e, "status", None) or getattr(e, "code", None)
        if code in (400, 405, 413, 415, 422) or \
                re.search(r"\b(400|405|413|415|422)\b", msg):
            return {"ok": True, "vision_rejected": True, "text": "",
                    "question": q, "reason": "endpoint_rejected_image",
                    "note": "this model endpoint rejected the image "
                            "(no vision support)"}
        from . import desktop_input as di
        raise di.InputError("vision call failed: " + msg[:120]) from None
    text = ""
    try:
        choices = doc.get("choices") if isinstance(doc, dict) else None
        if choices:
            msg0 = choices[0].get("message") or {}
            text = _plain(msg0.get("content"))
    except Exception:  # noqa: BLE001
        text = ""
    if not text:
        return {"ok": True, "vision_rejected": False, "text": "",
                "question": q, "reason": "empty_answer"}
    return {"ok": True, "vision_rejected": False, "text": text,
            "question": q, "bytes": len(raw)}


def explain(path=None, *, max_chars: int = 4000, vision: bool = True,
            which=None, runner=None, client=None, cfg=None) -> dict:
    """OCR first; when there is no OCR text and `vision` is allowed, try the
    configured model with the image. Always returns ok+engine or raises."""
    out = {"ok": True, "engine": "", "text": "", "lang": "",
           "vision_rejected": False, "note": "", "chars": 0}
    try:
        ocr = ocr_auto(path, max_chars=max_chars, which=which, runner=runner)
        out.update(engine="ocr", text=ocr.get("text") or "",
                   lang=ocr.get("lang") or "", chars=ocr.get("chars") or 0)
        if out["text"]:
            return out
    except Exception as e:  # noqa: BLE001 — OCR absence is NOT a failure
        out["note"] = str(e)[:160]
    if not vision:
        return out
    try:
        v = describe(path, client=client, cfg=cfg)
    except Exception as e:  # noqa: BLE001
        if not out["note"]:
            out["note"] = str(e)[:160]
        return out
    if v.get("vision_rejected"):
        out["vision_rejected"] = True
        out["note"] = (out["note"] + " · " if out["note"] else "") + \
            str(v.get("note") or "endpoint rejected the image")
        return out
    if v.get("text"):
        out.update(engine="vision", text=v["text"], chars=len(v["text"]))
    return out


def ocr_preflight(*, which=None, runner=None) -> dict:
    """Read-only summary of local OCR availability and language packs."""
    exe = (os.environ.get("AIDOG_TESSERACT") or "").strip()         or (which or _which)("tesseract")
    if not exe:
        return {"available": False, "engine": "", "langs": [],
                "pick": "", "why": "tesseract is not installed"}
    langs = _ocr_langs(exe, runner)
    return {"available": True, "engine": "tesseract", "langs": langs[:16],
            "pick": pick_lang(langs), "why": ""}
