"""mycore.voicecast — who the dog sounds like: persona x tone -> engine args.

Design authority: docs/design/voice_cast_design.md (car V-A).

The table below is the whole feature: six built-in characters, each with a
pair of real `edge-tts` voices (one per supported language) and two to four
NAMED TONES. A tone is not a vibe — it is an explicit (rate, pitch, volume)
triplet the engine accepts, so "what will change" is answerable.

Contracts (asserted by mycore/tests/run.py `voicecast:` lane):

* NO INVENTED VOICE IDS. Every id in the table is in the product's own
  verified list (a live `edge-tts --list-voices` run, 2026-12-08). The probe
  below re-checks at runtime and every absence is reported, never silently
  substituted.
* NO NETWORK IN A RESOLVE. `resolve` is pure; only `probe` shells out, caches
  for a day, and is never called from a request path that must not block.
* THE STYLE LINE IS WORDING, NOT SOUND. `style_line` returns one bounded
  sentence that changes how the dog writes; the voice is the tone triple.
* HONEST GAPS. There is no dedicated zh child voice in the live list (proven
  2026-12-08): the zh `child` persona is the child-ish voice with a raised
  pitch, and `note` says so instead of pretending.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402  (profile state seam)

STATE_DIR = "voicecast"
PROBE_FILE = "voices.json"
PROBE_TTL = 86400            # one day
PROBE_TIMEOUT = 60

MAX_HABIT_CHARS = 200
MAX_STYLE_CHARS = 200
SLIDER_RANGE = {"rate": (-30, 30), "pitch": (-20, 20), "volume": (-20, 20)}

VOICE_ID_RE = re.compile(r"[a-z]{2,3}-[A-Z]{2}-[A-Za-z0-9]{3,40}Neural\Z")

# ------------------------------------------------------------------ tones ---
# One triplet per tone, in the units edge-tts accepts (`+10%`, `-2Hz`).
TONES: dict = {
    "calm": {"rate": "-8%", "pitch": "-2Hz", "volume": "-5%"},
    "warm": {"rate": "-3%", "pitch": "+0Hz", "volume": "+0%"},
    "bright": {"rate": "+8%", "pitch": "+3Hz", "volume": "+3%"},
    "firm": {"rate": "-5%", "pitch": "-4Hz", "volume": "+6%"},
    "lively": {"rate": "+12%", "pitch": "+5Hz", "volume": "+5%"},
    "gentle": {"rate": "-6%", "pitch": "+1Hz", "volume": "-6%"},
    "playful": {"rate": "+10%", "pitch": "+8Hz", "volume": "+4%"},
    "shy": {"rate": "-12%", "pitch": "+4Hz", "volume": "-10%"},
    "formal": {"rate": "-2%", "pitch": "-1Hz", "volume": "+2%"},
}

# --------------------------------------------------------------- personas ---
# `voices` = the live-verified pair; `fallback` = today's shipped pair
# (SAY_VOICES), used when a probed voice disappears; `style` = the built-in
# one-line speaking habit (English, bounded); `tones` = the persona's own
# subset, in display order.
PERSONAS: dict = {
    "mature-male": {
        "gender": "male",
        "voices": {"en": "en-GB-RyanNeural", "zh": "zh-CN-YunjianNeural"},
        "tones": ("calm", "warm", "firm"),
        "style": "Steady and unhurried; lead with the answer, keep the tone level.",
    },
    "bright-male": {
        "gender": "male",
        "voices": {"en": "en-US-GuyNeural", "zh": "zh-CN-YunxiNeural"},
        "tones": ("lively", "warm"),
        "style": "Upbeat and friendly; short sentences, one idea at a time.",
    },
    "warm-female": {
        "gender": "female",
        "voices": {"en": "en-GB-SoniaNeural", "zh": "zh-CN-XiaoxiaoNeural"},
        "tones": ("warm", "calm", "bright"),
        "style": "Warm and plain-spoken; explain rather than instruct, no exclamation marks.",
    },
    "bright-female": {
        "gender": "female",
        "voices": {"en": "en-US-JennyNeural", "zh": "zh-CN-XiaoyiNeural"},
        "tones": ("bright", "gentle"),
        "style": "Brisk and clear; get to the point, then offer one next step.",
    },
    "child": {
        "gender": "child",
        "voices": {"en": "en-US-AnaNeural", "zh": "zh-CN-XiaoyiNeural"},
        "tones": ("playful", "shy"),
        "style": "Simple words, curious tone, ask before assuming.",
        "note": "zh has no dedicated child voice in the live engine list; "
                "the zh side is the child-ish female voice with a raised pitch",
        "pitch_bias": {"en": "+0Hz", "zh": "+8Hz"},
    },
    "news": {
        "gender": "neutral",
        "voices": {"en": "en-US-ChristopherNeural", "zh": "zh-CN-YunyangNeural"},
        "tones": ("formal", "calm"),
        "style": "Neutral and factual; state the facts, then the implication.",
    },
}

CAST_IDS = tuple(PERSONAS)
DEFAULT_CAST = "warm-female"
DEFAULT_TONE = "warm"
SHIPPED_VOICES = {"en": "en-GB-RyanNeural", "zh": "zh-CN-YunxiNeural"}
LANGS = ("en", "zh")


class VoicecastError(RuntimeError):
    """Chat-safe failure: a field name and the expected shape, never a value."""


# ----------------------------------------------------------------- grammar ---
def parse_cast(block: object) -> dict:
    """Parse the cast half of `mycore.conversation` (first error, shape only).

    Accepted keys: `cast`, `tone`, `cast_style`, `custom`. Returns the
    normalized four-key dict; an absent block yields the shipped default.
    """
    if block is None:
        return dict(DEFAULT_SETTINGS)
    if not isinstance(block, dict):
        raise VoicecastError("mycore.conversation must be an object")
    out = dict(DEFAULT_SETTINGS)
    if "cast" in block:
        cast = block["cast"]
        if cast not in CAST_IDS and cast != "custom":
            raise VoicecastError(
                "mycore.conversation.cast must be one of: "
                + "|".join(CAST_IDS + ("custom",)))
        out["cast"] = cast
    if "cast_style" in block:
        val = block["cast_style"]
        if not isinstance(val, bool):
            raise VoicecastError(
                "mycore.conversation.cast_style must be true/false")
        out["cast_style"] = val
    if "tone" in block:
        tone = block["tone"]
        if tone not in TONES:
            raise VoicecastError(
                "mycore.conversation.tone must be one of: "
                + "|".join(sorted(TONES)))
        out["tone"] = tone
    if "custom" in block:
        out["custom"] = parse_custom(block["custom"])
    # A tone must belong to the RESOLVED persona; a hand-edited pair that
    # does not is refused here rather than quietly substituting one.
    cast = out["cast"]
    if cast != "custom":
        allowed = PERSONAS[cast]["tones"]
        if out["tone"] not in allowed:
            raise VoicecastError(
                f"mycore.conversation.tone for cast '{cast}' must be one of: "
                + "|".join(allowed))
    return out


def parse_custom(block: object) -> dict:
    """The custom persona: two voice ids, three bounded sliders, one habit."""
    if block is None:
        return dict(DEFAULT_CUSTOM)
    if not isinstance(block, dict):
        raise VoicecastError("mycore.conversation.custom must be an object")
    unknown = [k for k in block if k not in CUSTOM_KEYS]
    if unknown:
        raise VoicecastError(
            "mycore.conversation.custom: unknown field "
            f"'{str(unknown[0])[:32]}'")
    out = dict(DEFAULT_CUSTOM)
    for lang in LANGS:
        key = "voice_" + lang
        if key in block:
            val = block[key]
            # "" = not chosen yet (the shipped default resolves it at call
            # time), so a document the console echoed back round-trips.
            if val == "":
                out[key] = ""
                continue
            if not isinstance(val, str) or not VOICE_ID_RE.fullmatch(val):
                raise VoicecastError(
                    f"mycore.conversation.custom.{key} must be a voice id "
                    "like en-GB-SoniaNeural")
            out[key] = val
    for key, (lo, hi) in SLIDER_RANGE.items():
        if key in block:
            val = block[key]
            if isinstance(val, bool) or not isinstance(val, int) \
                    or not lo <= val <= hi:
                raise VoicecastError(
                    f"mycore.conversation.custom.{key} must be an integer "
                    f"in {lo}..{hi}")
            out[key] = val
    if "habit" in block:
        val = block["habit"]
        if not isinstance(val, str):
            raise VoicecastError(
                "mycore.conversation.custom.habit must be a string")
        val = val.strip()
        if len(val) > MAX_HABIT_CHARS:
            raise VoicecastError(
                "mycore.conversation.custom.habit holds at most "
                f"{MAX_HABIT_CHARS} characters")
        out["habit"] = val
    return out


CUSTOM_KEYS = frozenset({"voice_en", "voice_zh", "rate", "pitch", "volume",
                         "habit"})
DEFAULT_CUSTOM: dict = {"voice_en": "", "voice_zh": "", "rate": 0, "pitch": 0,
                        "volume": 0, "habit": ""}
DEFAULT_SETTINGS: dict = {"cast": DEFAULT_CAST, "tone": DEFAULT_TONE,
                          "cast_style": True, "custom": dict(DEFAULT_CUSTOM)}


# ---------------------------------------------------------------- resolve ---
def resolve(cast: str, tone: str, lang: str, *,
            custom: dict | None = None,
            available: set[str] | frozenset[str] | None = None) -> dict:
    """(cast, tone, lang) -> the engine arguments. Pure; never raises.

    `available`, when given, is the probe's id set: a voice that is not in it
    falls back to the persona's shipped voice and the result says so
    (`fallback: True`), so a caller can log it. An unknown cast or tone falls
    back to the shipped default rather than failing a turn.
    """
    lang = lang if lang in LANGS else "en"
    if cast == "custom":
        spec = custom or DEFAULT_CUSTOM
        voice = str(spec.get("voice_" + lang) or "").strip()
        if not VOICE_ID_RE.fullmatch(voice):
            voice = SHIPPED_VOICES[lang]
        base = {"rate": _pct(int(spec.get("rate") or 0)),
                "pitch": _hz(int(spec.get("pitch") or 0)),
                "volume": _pct(int(spec.get("volume") or 0))}
        out = {"cast": "custom", "tone": tone if tone in TONES else DEFAULT_TONE,
               "lang": lang, "voice": voice, **base, "fallback": False,
               "note": ""}
    else:
        persona = PERSONAS.get(cast) or PERSONAS[DEFAULT_CAST]
        tones = persona["tones"]
        tone = tone if tone in tones else tones[0]
        voice = persona["voices"][lang]
        triple = dict(TONES[tone])
        bias = (persona.get("pitch_bias") or {}).get(lang)
        if bias:
            triple["pitch"] = bias
        out = {"cast": cast if cast in PERSONAS else DEFAULT_CAST,
               "tone": tone, "lang": lang, "voice": voice, **triple,
               "fallback": False, "note": str(persona.get("note") or "")}
    if available is not None and out["voice"] not in available:
        out["fallback"] = True
        out["voice"] = SHIPPED_VOICES[lang]
    return out


def _pct(value: int) -> str:
    return f"{value:+d}%"


def _hz(value: int) -> str:
    return f"{value:+d}Hz"


def style_line(cast: str, custom: dict | None = None) -> str:
    """The one-sentence speaking habit (wording, never sound). Bounded."""
    if cast == "custom":
        text = str((custom or DEFAULT_CUSTOM).get("habit") or "").strip()
    else:
        text = str((PERSONAS.get(cast) or PERSONAS[DEFAULT_CAST]).get("style")
                   or "")
    return text[:MAX_STYLE_CHARS]


def tones_for(cast: str) -> tuple:
    """The tones a cast offers, in display order (custom = every tone)."""
    if cast == "custom":
        return tuple(TONES)
    return tuple((PERSONAS.get(cast) or PERSONAS[DEFAULT_CAST])["tones"])


def describe() -> list[dict]:
    """The catalog the console renders: id, gender, per-language voices,
    tones and the built-in style. Names only — no credential, no URL."""
    rows = []
    for cid, p in PERSONAS.items():
        rows.append({"id": cid, "gender": p["gender"],
                     "voices": dict(p["voices"]), "tones": list(p["tones"]),
                     "style": p["style"], "note": str(p.get("note") or "")})
    return rows


# ------------------------------------------------------------------ probe ---
def probe_path(state_dir: str | Path | None = None) -> Path:
    root = Path(state_dir) if state_dir else pp.state_dir()
    return root / STATE_DIR / PROBE_FILE


def load_probe(state_dir: str | Path | None = None) -> dict:
    """The cached probe -> {"at": float, "voices": [ids]}. Never raises."""
    try:
        doc = json.loads(probe_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"at": 0.0, "voices": []}
    if not isinstance(doc, dict):
        return {"at": 0.0, "voices": []}
    voices = [v for v in (doc.get("voices") or []) if isinstance(v, str)]
    at = doc.get("at") if isinstance(doc.get("at"), (int, float)) else 0.0
    return {"at": float(at), "voices": voices}


def available(state_dir: str | Path | None = None) -> set[str] | None:
    """The probed id set, or None when no probe has ever succeeded.

    None is a MEANINGFUL answer: `resolve` then trusts the declared table
    (it was verified in the product's own build) instead of falling back.
    """
    doc = load_probe(state_dir)
    return set(doc["voices"]) if doc["voices"] else None


def probe(*, force: bool = False, state_dir: str | Path | None = None,
          now: float | None = None,
          runner=None, which=None) -> dict:
    """Refresh the cached voice list (one shell-out, cached one day).

    Returns {"ok", "voices", "cached", "error"}. A missing engine or a failed
    command leaves the previous cache untouched and reports the error — the
    resolver's documented behaviour is what keeps speech working.
    """
    t = float(now if now is not None else time.time())
    doc = load_probe(state_dir)
    if not force and doc["voices"] and t - doc["at"] < PROBE_TTL:
        return {"ok": True, "voices": len(doc["voices"]), "cached": True,
                "error": ""}
    binary = (which or shutil.which)("edge-tts")
    if not binary:
        return {"ok": False, "voices": len(doc["voices"]), "cached": bool(doc["voices"]),
                "error": "engine absent"}
    run = runner or _run_list_voices
    try:
        names = run(binary)
    except Exception as e:  # noqa: BLE001 — a probe failure is not a crash
        return {"ok": False, "voices": len(doc["voices"]),
                "cached": bool(doc["voices"]), "error": type(e).__name__}
    names = sorted({n for n in names if VOICE_ID_RE.fullmatch(n)})
    if not names:
        return {"ok": False, "voices": len(doc["voices"]),
                "cached": bool(doc["voices"]), "error": "no voices parsed"}
    try:
        path = probe_path(state_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(json.dumps({"at": t, "voices": names},
                                  separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass                      # a cache write failure never blocks speech
    return {"ok": True, "voices": len(names), "cached": False, "error": ""}


def _run_list_voices(binary: str) -> list[str]:
    """`edge-tts --list-voices` -> the id column. One call, bounded."""
    env = dict(os.environ)
    proc = subprocess.run([binary, "--list-voices"], capture_output=True,
                          text=True, timeout=PROBE_TIMEOUT, env=env)
    if proc.returncode != 0:
        raise VoicecastError("list-voices failed")
    names = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split()
        if parts:
            names.append(parts[0].strip())
    return names
