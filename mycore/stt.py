"""mycore.stt — local speech-to-text (car 4c media face, car VOICE-2 ears).

Two engines behind one contract, because the owner's complaint was accuracy:

  available()   probes without loading a model
  transcribe()  decodes the audio itself; returns
                {"text", "language", "duration", "engine", "model"}

**SenseVoice** (`sherpa-onnx`, the shipped preference) is a 163 MB int8 ONNX
model from k2-fsa's release channel. Measured on this machine, 2026-12-15,
against four real clips (edge-tts speech, 2.9 s - 7.2 s):

    clip                                            sensevoice   whisper-small
    \u6253\u5f00\u8bbe\u7f6e\uff0c\u5e2e\u6211\u628a\u4eca\u5929\u7684\u9884\u7b97\u6539\u5230\u4e94\u5341\u5757\u3002       100%        100%
    \u5173\u6389\u8bed\u97f3\uff0c\u5207\u5230\u6587\u5b57\u8f93\u5165\u3002                         100%        100%
    \u4eca\u5929\u4e0b\u5348\u4e09\u70b9\u63d0\u9192\u6211\u53bb\u4e00\u8d9f\u94f6\u884c\u2026            100%        100%
    "Remind me to call the bank at three..."        100%        100%

    whisper-tiny mis-heard the Chinese word for "voice" (it wrote the characters
    for "by sound"), and whisper-base mis-heard "reimbursement" as "explosive
    sale" - the same class of mis-hearing the owner reported. Both also answered
    in TRADITIONAL characters on every Chinese clip.

So: SenseVoice when it is installed, whisper otherwise, and the whisper path
carries `WHISPER_PROMPT` - a Chinese sentence in Simplified characters, which
flips whisper's Traditional output to Simplified and (measured on `base`) turns
that first mis-hearing back into the right word without touching English
accuracy. Forcing `language="zh"` is NOT done: it corrupted the English clip
into Chinese, so the prompt is the only lever and the language is left for
whisper to decide.

**Which weight answers a press** (car 4c, unchanged): whisper `model="auto"`
takes the LARGEST size already on disk — small > base > tiny — and falls back
to base when nothing is cached. Accuracy is not monotonic in size on the same
clip (base mis-heard a four-character command while tiny and small both got it
right), so an install that carries a better model never silently settles for
the worse one.

**Model provisioning** is `python3 -m mycore.stt install` (download, verify,
unpack into the profile's state dir). The console never downloads: it is a
reader and prints the command (`describe()`), the same shape as car HUB-8's
key recipe.

Known incompatibility (proven 2026-10-23): faster_whisper.audio.decode_audio
calls av.open(..., metadata_errors=...) which av 19 rejects — so decoding is
done here by hand: av.open(BytesIO) -> AudioResampler("s16","mono",16000)
-> float32 / 32768 -> engine. Everything stdlib except the optional engines,
av and numpy. English comments per repo i18n policy (the one Chinese string is
a \\u-escaped model prompt, because a prompt is not UI copy).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.request
from pathlib import Path

from lib import profile_paths as pp  # noqa: E402  (profile state seam)

# ---------------------------------------------------------------- contract ---
ENGINES = ("sensevoice", "whisper")
AUTO = "auto"                        # best engine already on disk
MODELS = ("tiny", "base", "small")   # whisper weight sizes (kept: legacy)
SAMPLE_RATE = 16000

# SenseVoice (k2-fsa release channel). 2024-07-17 general multilingual beats
# the 2025-09-09 Cantonese-tuned build on BOTH axes measured here: it
# punctuates Chinese and it hears English correctly, at the same speed.
SENSEVOICE_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
SENSEVOICE_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                  "asr-models/" + SENSEVOICE_NAME + ".tar.bz2")
SENSEVOICE_BYTES = 162_600_000       # published asset size, for an honest ETA
SENSEVOICE_FILES = ("model.int8.onnx", "tokens.txt")
# Fallback mirror when GitHub's release-assets host is blocked (measured on a
# real Mac: github.com answers, release-assets.githubusercontent.com times
# out). Same model repository, two individual files; the console install
# button downloads these into the same state folder. This is a file mirror,
# not a second engine or a cloud dependency.
SENSEVOICE_MIRROR_BASE = (
    "https://hf-mirror.com/csukuangfj/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main")
INSTALL_COMMAND = "python3 -m mycore.stt install"

# Python packages the local engines need (same pins the portable runtime uses;
# pip resolves any transitive deps). Model files alone are not enough: without
# sherpa_onnx/av the console still reports speech recognition unavailable.
RUNTIME_DEPS = (
    ("sherpa_onnx", "sherpa-onnx==2.0.4"),
    ("numpy", "numpy==2.2.6"),
    ("av", "av==14.1.0"),
)

# Whisper's own context, in Chinese, so it answers in Simplified. Escaped on
# purpose: source files stay ASCII (the locale packs are the only CJK files).
WHISPER_PROMPT = ("\u4ee5\u4e0b\u662f\u666e\u901a\u8bdd\u7684\u53e5"
                  "\u5b50\uff0c\u8bf7\u7528\u7b80\u4f53\u4e2d\u6587\u3002")
WHISPER_BEAM = 5                     # accuracy over latency: 5 measured free

# --- quality: what the ears can tell about their OWN answer (car VOICE-3) ---
# Every signal below is arithmetic over facts the call already has (audio
# length, the text, which engine answered). No second model call, no network,
# no stored text: the point is to stop a mis-hearing from arriving as a
# confident sentence, which is the only thing that makes it expensive.
QUALITY_MIN_UPS = 0.4      # units per second below which nobody was talking
QUALITY_MAX_UPS = 12.0     # above which the model filled a silence
QUALITY_SHORT_UPS = 2      # a long clip carrying two units is not a sentence
QUALITY_SHORT_SEC = 2.5    # ...and "long" starts here (a 3 s clip, 2 words)
QUALITY_REPEAT_UNITS = 4   # one-word repeats are people, not loops
QUALITY_MIN_SEC = 1.0      # no rate verdict on a 0.4 s tap
WEAK_WEIGHTS = ("tiny", "base")   # measured mis-hearers (see header)

# Canned answers these engines produce when the clip is only silence. Exact
# matches after squashing (no spaces, no punctuation, lowercase) so a real
# sentence that merely contains "subtitles" is never caught. ASCII-escaped:
# the source tree stays CJK-free on purpose.
HALLUCINATIONS = (
    "thankyou", "thankyouverymuch", "thanksforwatching",
    "thankyouforwatching", "pleasesubscribe", "subscribetomychannel",
    "subtitlesbytheamaraorgcommunity",
    "\u8c22\u8c22\u89c2\u770b",                    # "thanks for watching"
    "\u8c22\u8c22\u5927\u5bb6\u89c2\u770b",        # "thanks everybody"
    "\u611f\u8c22\u89c2\u770b",                    # "thanks for watching"
    "\u611f\u8c22\u5927\u5bb6",                    # "thanks everybody"
    "\u8bf7\u4e0d\u541d\u70b9\u8d5e",              # "please like"
    "\u660e\u955c\u4e0e\u70b9\u70b9",              # a whisper-zh fixture line
    "\u4f18\u4f18\u72ec\u64ad\u5267\u573a",        # a whisper-zh fixture line
)

# Script ranges used by clean_text() and by the "is this Chinese?" question.
# A model's own language tag is not trusted: the Cantonese-tuned build tags
# every clip `<|yue|>`, including English ones.
_IDEOGRAPH = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_KANA = "\u3040-\u30ff\u31f0-\u31ff"
_HANGUL = "\uac00-\ud7af\u1100-\u11ff"

_lock = threading.Lock()
_cache: dict[str, object] = {}          # engine/size key -> loaded model


class SttError(RuntimeError):
    """Honest STT failure; message carries context, never payload bytes."""


# ------------------------------------------------------------------ paths ---
def models_root() -> Path:
    """Where engine weights live: `AIDOG_STT_DIR`, else the profile state dir.

    Runtime state, not code: the installer writes here and a fresh clone has
    nothing (which is exactly what `installed()` reports)."""
    env = os.environ.get("AIDOG_STT_DIR", "").strip()
    if env:
        return Path(env)
    return pp.state_dir() / "stt"


def sensevoice_dir() -> Path:
    return models_root() / SENSEVOICE_NAME


def sensevoice_ready() -> bool:
    """Both files present and non-empty (a half-extracted folder is not ready)."""
    root = sensevoice_dir()
    try:
        return all((root / name).is_file() and (root / name).stat().st_size > 0
                   for name in SENSEVOICE_FILES)
    except OSError:
        return False


def _hub_dir() -> Path:
    """HuggingFace cache root (whisper weights live there)."""
    env = os.environ.get("HF_HUB_CACHE", "").strip()
    if env:
        return Path(env)
    hf = os.environ.get("HF_HOME", "").strip()
    if hf:
        return Path(hf) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def _cached(size: str) -> bool:
    """True when the Systran weight snapshot for `size` is already on disk
    (probing the cache never loads the model)."""
    root = _hub_dir() / f"models--Systran--faster-whisper-{size}"
    snap = root / "snapshots"
    try:
        return snap.is_dir() and any(p.is_file() for p in snap.rglob("*"))
    except OSError:
        return False


def whisper_models() -> list[str]:
    """The sizes on disk, largest first (what `auto` would pick first)."""
    return [size for size in ("small", "base", "tiny") if _cached(size)]


def pick_model() -> str:
    """The weight size an `auto` request resolves to: the largest cached one
    (small > base > tiny), else base -- which is what every install did before
    this rule existed, so nothing on disk changes behaviour."""
    return (whisper_models() or ["base"])[0]


# ----------------------------------------------------------------- engin ---
def _module_ok(name: str) -> bool:
    try:
        __import__(name)
    except Exception:  # noqa: BLE001 — missing dep = that engine is absent
        return False
    return True


def missing_runtime_deps() -> list[str]:
    """Pip requirement strings for engine packages missing on this host."""
    return [pkg for mod, pkg in RUNTIME_DEPS if not _module_ok(mod)]


def install_runtime_deps(packages: list[str] | None = None,
                         progress=None) -> dict:
    """Install the missing engine packages with this interpreter's pip."""
    pkgs = list(packages if packages is not None else missing_runtime_deps())
    if not pkgs:
        return {"installed": False, "packages": []}
    if progress:
        try: progress("deps", 0, len(pkgs))
        except Exception: pass
    cmd = [sys.executable, "-m", "pip", "install", "--no-input",
           "--disable-pip-version-check", "--no-warn-script-location", *pkgs]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        raise SttError("dependency install timed out") from None
    except OSError as e:
        raise SttError(f"dependency install unavailable: {type(e).__name__}") from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or ["no output"]
        raise SttError(f"dependency install failed: {detail[0][:160]}")
    # importlib caches negative results? Python module cache resets on import
    import importlib
    for mod, _pkg in RUNTIME_DEPS:
        try:
            importlib.invalidate_caches()
        except Exception:
            pass
    if missing_runtime_deps():
        raise SttError("dependency install finished but imports still fail")
    return {"installed": True, "packages": pkgs}


def pick_engine(prefer: str = AUTO) -> str:
    """Which engine a press would use: "" when neither can run.

    `auto` prefers SenseVoice (measured: right on every Chinese clip we have,
    and ~35x faster than real time); whisper is the honest fallback for
    installs that never fetched the model."""
    if prefer not in (AUTO,) + ENGINES:
        raise SttError(f"unsupported engine '{prefer}' "
                       f"(expected {AUTO}|{'|'.join(ENGINES)})")
    sense = sensevoice_ready() and _module_ok("sherpa_onnx")
    whisper = bool(whisper_models()) and _module_ok("faster_whisper")
    if prefer == "sensevoice":
        return "sensevoice" if sense else ""
    if prefer == "whisper":
        return "whisper" if whisper else ""
    if sense:
        return "sensevoice"
    return "whisper" if whisper else ""


def available() -> bool:
    """Import check + weight probe for EITHER engine; never loads a model."""
    try:
        return bool(pick_engine())
    except SttError:
        return False


def describe(prefer: str = AUTO) -> dict:
    """The facts a console row may print — no paths, no weights, no guesses.

    `engine` is what a press would use under `prefer` ("" when that engine is
    not installed), so the row can say "SenseVoice is listening" or "you picked
    SenseVoice but it is not here" without a second read. `command` is the one
    line that changes the answer."""
    try:
        engine = pick_engine(prefer)
    except SttError:
        engine = ""
    sense = sensevoice_ready()
    whisper = whisper_models()
    return {
        "prefer": prefer,
        "engine": engine,
        "installed": {"sensevoice": sense, "whisper": whisper},
        "sensevoice": {"name": SENSEVOICE_NAME, "bytes": SENSEVOICE_BYTES},
        "whisper": {"resolved": pick_model() if whisper else ""},
        "command": INSTALL_COMMAND,
        # car VOICE-4: the door the sentence points at. A person deciding
        # whether to spend 163 MB deserves the number BEFORE the click, not
        # after a progress bar. Rounded megabytes only — never a path.
        "install_mb": install_mb(),
    }


def install_mb() -> int:
    """How big the better engine is, in whole megabytes (10^6, like a shop)."""
    return int(round(SENSEVOICE_BYTES / 1_000_000))


# ------------------------------------------------------------- text clean ---
def clean_text(raw: str) -> str:
    """SenseVoice/whisper output -> the sentence a person reads.

    Drops the model's control tokens (`<|zh|>`, `<|NEUTRAL|>`, `<|withitn|>`),
    turns the sentencepiece boundary marker into a space, closes the spaces
    CJK does not want ("\u4f60 \u597d" -> "\u4f60\u597d"), and collapses runs of whitespace.
    Pure and total: any string in, a (possibly empty) string out."""
    import re

    text = str(raw or "")
    text = re.sub(r"<\|[^|>]*\|>", "", text)
    text = text.replace("\u2581", " ").replace("\u0120", " ")
    # A space between two ideographs/kana/hangul is punctuation noise.
    text = re.sub(rf"(?<=[{_IDEOGRAPH}{_KANA}{_HANGUL}])\s+"
                  rf"(?=[{_IDEOGRAPH}{_KANA}{_HANGUL}])", "", text)
    # ...and so is a space on either side of full-width punctuation
    # (a full-width comma followed by a space is not how the sentence is written).
    cjk_punct = ("\uff0c\u3002\uff01\uff1f\u3001\uff1b\uff1a"
                 "\uff08\uff09\u201c\u201d\u2018\u2019")
    text = re.sub(rf"\s+(?=[{cjk_punct}])", "", text)
    text = re.sub(rf"(?<=[{cjk_punct}])\s+", "", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def looks_chinese(text: str) -> bool:
    """True when the recognised text is Chinese rather than kana/hangul/Latin.

    Pure script counting, because the model's `lang` tag lied (see header)."""
    ideo = sum(1 for ch in text if "\u3400" <= ch <= "\u9fff"
               or "\uf900" <= ch <= "\ufaff")
    kana = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff"
               or "\u31f0" <= ch <= "\u31ff")
    hangul = sum(1 for ch in text if "\uac00" <= ch <= "\ud7af"
                 or "\u1100" <= ch <= "\u11ff")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    if kana or hangul:
        return False
    return ideo > 0 and ideo >= latin


# ---------------------------------------------------------------- quality ---
def _squash(text: str) -> str:
    """Comparison form: no spaces, no punctuation, lowercase.

    Used for the canned-phrase and repeat tests only — never for what the
    person reads."""
    import re

    keep = [ch for ch in str(text or "").lower()
            if ch.isalnum() and not ("\u3000" <= ch <= "\u303f")]
    return "".join(keep)


def units(text: str) -> int:
    """How much was actually SAID, in units a person would count.

    One unit per ideograph/kana/hangul syllable plus one per Latin/number
    word, so a rate threshold means the same thing in both scripts: three
    Chinese characters and three English words are both "three units".
    """
    import re

    body = str(text or "")
    cjk = 0
    for ch in body:
        if ("\u3400" <= ch <= "\u4dbf" or "\u4e00" <= ch <= "\u9fff"
                or "\uf900" <= ch <= "\ufaff" or "\u3040" <= ch <= "\u30ff"
                or "\uac00" <= ch <= "\ud7af"):
            cjk += 1
    return cjk + len(re.findall(r"[0-9A-Za-z]+", body))


def judge(text: str, *, duration: float = 0.0, engine: str = "",
          model: str = "", previous: str = "") -> dict:
    """What can be said about this transcript WITHOUT a second model call.

    Returns {verdict, flags, units, per_sec, seconds, engine, model, noise}.
    `verdict` is one of `ok` / `doubtful` / `empty`; `flags` names every
    signal (a flag list is evidence, a verdict is an opinion). `noise` is the
    ONE case that may be dropped instead of shown: the engine answered with a
    canned line that only silence produces.

    The text itself is never copied into the result — the caller already has
    it, and a judgement is not a place to keep a person's words."""
    clean = clean_text(text)
    n = units(clean)
    dur = max(0.0, float(duration or 0.0))
    flags: list[str] = []
    per_sec = None
    if n == 0:
        flags.append("empty")
    else:
        if dur >= QUALITY_MIN_SEC:
            per_sec = round(n / dur, 3)
            if per_sec < QUALITY_MIN_UPS:
                flags.append("thin")
            elif per_sec > QUALITY_MAX_UPS:
                flags.append("fast")
        if dur >= QUALITY_SHORT_SEC and n <= QUALITY_SHORT_UPS:
            flags.append("short")
        if _squash(clean) in HALLUCINATIONS:
            flags.append("canned")
        if (previous and n >= QUALITY_REPEAT_UNITS
                and _squash(clean) == _squash(previous)):
            flags.append("repeat")
    if str(engine) == "whisper" and str(model) in WEAK_WEIGHTS and n > 0:
        flags.append("weak")
    doubtful = {"thin", "fast", "short", "canned", "repeat"}
    if not n:
        verdict = "empty"
    elif doubtful & set(flags):
        verdict = "doubtful"
    else:
        verdict = "ok"
    return {"verdict": verdict, "flags": flags, "units": n,
            "per_sec": per_sec, "seconds": round(dur, 3),
            "engine": str(engine or ""), "model": str(model or ""),
            "noise": "canned" in flags}


# ---------------------------------------------------------------- decoding ---
def _decode(data: bytes) -> "object":
    """Bytes (mp3 / ogg-opus / webm-opus / wav ...) -> float32 mono 16 kHz."""
    if not isinstance(data, (bytes, bytearray, memoryview)) or not data:
        raise SttError("empty audio data")
    try:
        import av
        from av.audio.resampler import AudioResampler
    except Exception as e:  # noqa: BLE001
        raise SttError(f"decoder unavailable: {type(e).__name__}") from None
    try:
        with av.open(io.BytesIO(bytes(data))) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                raise SttError("no audio stream in input")
            resampler = AudioResampler("s16", "mono", SAMPLE_RATE)
            chunks = []
            for frame in container.decode(stream):
                chunks.extend(f.to_ndarray() for f in resampler.resample(frame))
            chunks.extend(f.to_ndarray() for f in resampler.resample(None))
    except SttError:
        raise
    except Exception as e:  # noqa: BLE001 — corrupt container, unsupported codec
        raise SttError(f"audio decode failed: {type(e).__name__}") from None
    if not chunks:
        raise SttError("empty audio after decode")
    try:
        import numpy as np
        arr = np.concatenate(chunks, axis=-1).reshape(-1).astype("float32")
    except Exception as e:  # noqa: BLE001
        raise SttError(f"audio decode failed: {type(e).__name__}") from None
    if arr.size == 0:
        raise SttError("empty audio after decode")
    return arr / 32768.0


def _sensevoice():
    """Lazy singleton: the recognizer (163 MB of weights) loads on first use."""
    with _lock:
        got = _cache.get("sensevoice")
        if got is not None:
            return got
        if not sensevoice_ready():
            raise SttError("sensevoice model not installed "
                           f"(run: {INSTALL_COMMAND})")
        try:
            import sherpa_onnx
            root = sensevoice_dir()
            model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(root / "model.int8.onnx"),
                tokens=str(root / "tokens.txt"),
                num_threads=2, use_itn=True, debug=False)
        except Exception as e:  # noqa: BLE001 — bad dep, corrupt weights
            raise SttError(f"sensevoice unavailable: {type(e).__name__}") from None
        _cache["sensevoice"] = model
        return model


def _load(size: str):
    """Lazy singleton per whisper size (thread-safe; first call pays the load)."""
    with _lock:
        got = _cache.get(size)
        if got is not None:
            return got
        try:
            from faster_whisper import WhisperModel
            model = WhisperModel(size, device="cpu", compute_type="int8",
                                 local_files_only=_cached(size))
        except Exception as e:  # noqa: BLE001 — cache miss + offline, bad dep
            raise SttError(f"model '{size}' unavailable: {type(e).__name__}") from None
        _cache[size] = model
        return model


def _run_sensevoice(audio) -> dict:
    engine = _sensevoice()
    try:
        stream = engine.create_stream()
        stream.accept_waveform(SAMPLE_RATE, audio)
        engine.decode_stream(stream)
        raw = stream.result.text or ""
    except Exception as e:  # noqa: BLE001
        raise SttError(f"transcription failed: {type(e).__name__}") from None
    return {"text": clean_text(raw), "engine": "sensevoice",
            "model": "sensevoice-int8",
            "language": "zh" if looks_chinese(raw) else ""}


def _run_whisper(audio, size: str, language: str | None) -> dict:
    engine = _load(size)
    try:
        segments, info = engine.transcribe(
            audio, beam_size=WHISPER_BEAM, language=language,
            initial_prompt=WHISPER_PROMPT)
        text = " ".join(seg.text.strip() for seg in segments)
    except SttError:
        raise
    except Exception as e:  # noqa: BLE001
        raise SttError(f"transcription failed: {type(e).__name__}") from None
    return {"text": clean_text(text), "engine": "whisper", "model": size,
            "language": str(getattr(info, "language", "") or "")}


def transcribe(data: bytes, *, engine: str = AUTO, model: str = AUTO,
               language: str | None = None) -> dict:
    """Decode `data` and transcribe it. Returns {"text", "language",
    "duration", "engine", "model"} (duration in seconds).

    Unavailable engine, bad size, undecodable or empty input raise SttError —
    never a silent empty string for broken input."""
    if model == AUTO:
        model = pick_model()
    if model not in MODELS:
        raise SttError(f"unsupported model '{model}' "
                       f"(expected {AUTO}|{'|'.join(MODELS)})")
    if language is not None:
        language = str(language).strip().lower() or None
        if language == "auto":
            language = None
    chosen = pick_engine(engine)
    if not chosen:
        raise SttError("speech-to-text unavailable "
                       f"(no local weights; run: {INSTALL_COMMAND})")
    audio = _decode(data)
    if chosen == "sensevoice":
        got = _run_sensevoice(audio)
    else:
        got = _run_whisper(audio, model, language)
    duration = len(audio) / SAMPLE_RATE
    # D2 ledger: one voice event for the daily anonymous scenario counts.
    # Lazy import + silent no-op — an inert or missing ledger never touches
    # transcription (and this call happens before the result is returned).
    try:
        from . import ledger as _ledger
        _ledger.note_event("voice")
    except Exception:  # noqa: BLE001 — reporting never breaks a call
        pass
    return {"text": got["text"], "language": got["language"],
            "duration": round(float(duration), 3),
            "engine": got["engine"], "model": got["model"]}


# ---------------------------------------------------------------- install ---
def _download(url: str, dest: Path, progress=None, expect: int = 0) -> int:
    """Copy `url` to `dest`, reporting (done, total) bytes. Returns the size."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    done = 0
    try:
        with urllib.request.urlopen(url, timeout=60) as src:  # noqa: S310
            total = int(src.headers.get("Content-Length") or expect or 0)
            with open(part, "wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress("download", done, total)
        if expect and done and abs(done - expect) > expect * 0.01:
            raise SttError(f"download size {done} does not match the published "
                           f"{expect} bytes")
        os.replace(part, dest)
        return done
    except SttError:
        part.unlink(missing_ok=True)
        raise
    except Exception as e:  # noqa: BLE001 — network, DNS, proxy, timeout
        part.unlink(missing_ok=True)
        raise SttError(f"download failed: {type(e).__name__}") from None


def _unpack(archive: Path, root: Path, progress=None) -> list[str]:
    """Extract the two weight files into `root`, atomically.

    The archive's top-level folder name is not trusted (releases have renamed
    it twice); the files are found by BASENAME and written to `root`, which is
    built in a temp sibling and renamed into place — a failed unpack never
    leaves a half-model that `sensevoice_ready()` would call installed."""
    tmp = root.with_suffix(".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    want = set(SENSEVOICE_FILES)
    got: list[str] = []
    try:
        with tarfile.open(archive, "r:bz2") as tar:  # noqa: S202 — fixed release
            for member in tar:
                if not member.isfile():
                    continue
                name = os.path.basename(member.name)
                if name not in want or name in got:
                    continue
                src = tar.extractfile(member)
                if src is None:
                    continue
                with open(tmp / name, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                got.append(name)
                if progress:
                    progress("extract", len(got), len(want))
        if want - set(got):
            raise SttError("archive is not a SenseVoice model "
                           f"(missing {', '.join(sorted(want - set(got)))})")
        shutil.rmtree(root, ignore_errors=True)
        os.replace(tmp, root)
        return sorted(got)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _download_mirror_files(root: Path, progress=None) -> tuple[list[str], int]:
    """Fetch the two model files from the mirror into `root`, atomically.

    The small token table goes first and the big ONNX weight last, so the
    progress reader ends on the meaningful denominator (the weight's
    Content-Length). A failed mirror download removes its temp dir and leaves
    any previously installed model untouched."""
    tmp = root.with_suffix(".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        for name in ("tokens.txt", "model.int8.onnx"):
            dest = tmp / name
            total += _download(f"{SENSEVOICE_MIRROR_BASE}/{name}", dest,
                               progress=progress)
            try:
                if not dest.is_file() or dest.stat().st_size <= 0:
                    raise SttError(f"mirror returned an empty {name}")
            except OSError as e:
                raise SttError(f"mirror file unreadable: {type(e).__name__}") from None
        shutil.rmtree(root, ignore_errors=True)
        os.replace(tmp, root)
        return sorted(SENSEVOICE_FILES), total
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install(*, url: str | None = None, root: Path | None = None,
            progress=None, force: bool = False, mirror: bool = True,
            deps: bool = False) -> dict:
    """Fetch and unpack SenseVoice. Idempotent: a ready model is a no-op.

    Returns {"installed", "skipped", "path", "files", "bytes"}. Raises
    SttError with an honest reason (network, wrong archive, disk) — a partial
    download is removed, never left as a fake install. With the default URL
    (no explicit `url`), a failed GitHub release download tries the file
    mirror before reporting failure; an explicitly supplied `url` is never
    second-guessed (fixtures stay offline)."""
    root = Path(root) if root else sensevoice_dir()
    if sensevoice_ready() and not force:
        out = {"installed": True, "skipped": True, "path": str(root),
               "files": list(SENSEVOICE_FILES), "bytes": 0}
        if deps:
            out["deps"] = install_runtime_deps(progress=progress)
        return out
    files: list[str] = []
    size = 0
    if url:
        archive = root.parent / (SENSEVOICE_NAME + ".tar.bz2")
        try:
            size = _download(url, archive, progress=progress, expect=0)
            files = _unpack(archive, root, progress=progress)
        finally:
            archive.unlink(missing_ok=True)
    else:
        primary_err = None
        archive = root.parent / (SENSEVOICE_NAME + ".tar.bz2")
        try:
            size = _download(SENSEVOICE_URL, archive, progress=progress,
                             expect=SENSEVOICE_BYTES)
            files = _unpack(archive, root, progress=progress)
        except SttError as e:
            primary_err = e
        finally:
            archive.unlink(missing_ok=True)
        if primary_err is not None:
            if not mirror:
                raise primary_err
            try:
                files, size = _download_mirror_files(root, progress=progress)
            except SttError as e:
                raise SttError(f"github: {primary_err}; mirror: {e}") from None
    if progress:
        progress("done", len(files), len(files))
    out = {"installed": sensevoice_ready() if root == sensevoice_dir()
           else all((root / n).is_file() and (root / n).stat().st_size > 0
                    for n in SENSEVOICE_FILES),
           "skipped": False, "path": str(root), "files": files, "bytes": size}
    if deps:
        out["deps"] = install_runtime_deps(progress=progress)
    return out


# -------------------------------------------------------------------- CLI ---
def _print_status() -> int:
    facts = describe()
    engine = facts["engine"] or "none"
    print(f"engine     : {engine}")
    print(f"sensevoice : {'installed' if facts['installed']['sensevoice'] else 'not installed'}"
          f"  ({SENSEVOICE_BYTES // 1_000_000} MB, {SENSEVOICE_NAME})")
    sizes = facts["installed"]["whisper"]
    print(f"whisper    : {', '.join(sizes) if sizes else 'no weights cached'}")
    print(f"models dir : {models_root()}")
    if not facts["installed"]["sensevoice"]:
        print(f"install    : {INSTALL_COMMAND}")
    return 0


def _print_install(progress) -> int:
    last = {"pct": -1}

    def report(stage: str, done: int, total: int) -> None:
        if stage == "download" and total:
            pct = int(done * 100 / total)
            if pct != last["pct"] and (pct % 5 == 0 or pct >= 100):
                last["pct"] = pct
                sys.stderr.write(f"\r  {pct:3d}%  {done / 1e6:6.1f} / "
                                 f"{total / 1e6:.1f} MB")
                sys.stderr.flush()
        elif stage == "extract":
            sys.stderr.write(f"\r  unpacking {done}/{total}")
            sys.stderr.flush()
        elif stage == "done":
            sys.stderr.write("\n")
    return report


def install_status_path() -> Path:
    """Where the console reads an in-flight model download from."""
    env = os.environ.get("AIDOG_STT_STATUS", "").strip()
    if env:
        return Path(env)
    return models_root().parent / "stt_install.json"


def read_install_status() -> dict:
    """Last install outcome, or {} when absent/unreadable (never raises)."""
    try:
        doc = json.loads(install_status_path().read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_install_status(state: str, **extra) -> None:
    try:
        import json as _json
        from datetime import datetime, timezone
        path = install_status_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"state": state,
               "at": datetime.now(timezone.utc).isoformat(), **extra}
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(_json.dumps(rec, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m mycore.stt",
                                 description="local speech-to-text engines")
    ap.add_argument("action", nargs="?", default="status",
                    choices=("status", "install"))
    ap.add_argument("--force", action="store_true",
                    help="re-download even when the model is already installed")
    ap.add_argument("--url", default="", help="override the archive URL")
    ap.add_argument("--no-deps", action="store_true",
                    help="skip installing the Python engine packages")
    args = ap.parse_args(argv)
    if args.action == "status":
        return _print_status()
    printer = _print_install(None)

    def progress(stage: str, done: int, total: int) -> None:
        try:
            printer(stage, done, total)
        except Exception:  # noqa: BLE001 — progress must never fail install
            pass
        if stage == "download":
            _write_install_status("running", stage="download", bytes=done,
                                  total=total, pid=os.getpid(), version=1)
        elif stage == "extract":
            _write_install_status("running", stage="extract", done=done,
                                  total=total, pid=os.getpid(), version=1)
        elif stage == "deps":
            _write_install_status("running", stage="deps", done=0,
                                  total=total, pid=os.getpid(), version=1)
        elif stage == "done":
            _write_install_status("done", version=1)

    _write_install_status("running", stage="start", bytes=0, total=None,
                          pid=os.getpid(), version=1)
    try:
        got = install(progress=progress, force=args.force,
                      url=args.url or None, deps=not args.no_deps)
    except SttError as e:
        _write_install_status("failed", reason=type(e).__name__, version=1)
        print(f"install failed: {e}", file=sys.stderr)
        return 1
    if got["skipped"]:
        print(f"already installed: {got['path']}")
    else:
        print(f"installed {', '.join(got['files'])} "
              f"({got['bytes'] / 1e6:.1f} MB) -> {got['path']}")
    deps_done = got.get("deps") or {}
    if deps_done.get("installed"):
        print("installed speech engine packages: "
              + ", ".join(deps_done.get("packages") or []))
    _write_install_status("done", version=1)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
