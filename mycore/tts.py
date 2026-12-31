"""mycore.tts — the one place a reply becomes audio (car M-B).

Design authority: docs/design/conversation_mode_design.md §2.3 and
docs/design/voice_cast_design.md §V2.

Two surfaces speak: the console (`POST /api/say`, a browser request) and
Telegram (`service._send_voice`, a chat reply). Before this module each had
its own idea of the engine, the cache and the budget; now both call here, so
there is

* ONE synthesis path — `synth_edge` (edge-tts, keyless) is the only caller of
  the binary. The console's BYOK leg stays in `web/server.py` because it is a
  different engine (the owner's credential, the owner's endpoint) and it must
  never silently fall back to edge.
* ONE cache — `web/.voice` (gitignored runtime state), keyed by
  `(voice, rate, pitch, volume, text)`, so two personas never serve each
  other's clip.
* ONE rate window — 8 requests per rolling minute, per process (design M4;
  the window is deliberately not a durable counter: a restart is a new
  process and a fresh budget).

Honest failure is the contract: a missing engine, a timeout or a non-zero
exit raises `TtsError`, and every caller degrades to text. Nothing here
returns fabricated silence.

Contracts (asserted by mycore/tests/run.py `tts:` lane):

* `synth_edge` never puts the spoken text in argv — it goes through a temp
  file (`--file`), so process listings cannot expose what the owner said.
* Tone flags are `--flag=value`, never two argv words: edge-tts' argparse
  reads a leading "-" as an option, so `--rate -8%` is a hard error and
  `--rate=-8%` is the documented form (voice_cast_design.md V2).
* `mp3_seconds` reads the frame headers and returns None rather than guessing
  — an unknown duration is simply omitted from the Telegram call.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CACHE_DIR = REPO / "web" / ".voice"     # gitignored audio cache (runtime state)

# The shipped pair: one voice per reply language. An unresolved cast (the
# console sent no spec, or the block is absent) falls back here.
SAY_VOICES = {"en": "en-GB-RyanNeural", "zh": "zh-CN-YunxiNeural"}

SYNTH_TIMEOUT = 25            # seconds; online engine on a flaky-proxy host
RATE_LIMIT = 8                # synthesis requests per rolling minute
RATE_WINDOW = 60.0
CACHE_KEEP = 200              # newest clips kept on disk

_times: deque = deque()
_lock = threading.Lock()


class TtsError(RuntimeError):
    """Chat-safe synthesis failure: the engine class, never a path or argv."""


def _edge_module_available() -> bool:
    """True when the bundled/site edge_tts package can run via `-m`."""
    try:
        import importlib.util
        return importlib.util.find_spec("edge_tts") is not None
    except Exception:  # noqa: BLE001 — probing must never raise
        return False


def edge_command() -> list[str] | None:
    """The keyless edge-tts command: installed binary first, then the module
    via this interpreter (portable folders bundle the package, not a PATH
    script; car VOICE-5). None when neither is present."""
    binary = shutil.which("edge-tts")
    if binary:
        return [binary]
    if _edge_module_available():
        import sys
        return [sys.executable, "-m", "edge_tts"]
    return None


def _win_sapi_command() -> str | None:
    """PowerShell binary for Windows System.Speech (SAPI) offline output."""
    import sys
    if sys.platform != "win32":
        return None
    return shutil.which("powershell") or shutil.which("pwsh")


def local_say_available() -> bool:
    """Offline speech fallback: macOS built-in `say`, Windows SAPI."""
    import sys
    if sys.platform == "darwin" and shutil.which("say"):
        return True
    return bool(_win_sapi_command())


def engine_available() -> bool:
    """True when a keyless speech engine can run here (presence only)."""
    return bool(edge_command()) or local_say_available()


def rate_ok() -> bool:
    """The ONE rolling-minute window shared by every speaking surface.

    A rate-limited caller degrades to text (honest, logged by the caller);
    it never waits, never queues and never drops the reply.
    """
    now = time.time()
    with _lock:
        while _times and now - _times[0] > RATE_WINDOW:
            _times.popleft()
        if len(_times) >= RATE_LIMIT:
            return False
        _times.append(now)
        return True


def reset_rate() -> None:
    """Test seam: start a window from zero (never called in production)."""
    with _lock:
        _times.clear()


def synth_edge(text: str, lang: str, spec: dict | None = None,
               cache_dir: str | Path | None = None) -> bytes:
    """Synthesize `text` with edge-tts; return the mp3 bytes.

    `spec` is the resolved voice cast entry ({voice, rate, pitch, volume})
    from `mycore.conversation.voice_spec`; the cache key includes the whole
    tuple, so two personas never serve each other's clip. `spec=None` keeps
    the pre-V-A behaviour (the shipped pair, no tone) — the documented
    rollback.

    `cache_dir` defaults to the repo's `web/.voice`; the console route passes
    its own `SAY_DIR` so a test that repoints one never desynchronizes the
    other. Raises `TtsError` on engine failure — the caller maps it to an
    honest error (5xx in HTTP, one text reply on Telegram).
    """
    if not isinstance(text, str) or not text.strip():
        raise TtsError("text is required")
    spec = spec if isinstance(spec, dict) else {}
    voice = str(spec.get("voice") or SAY_VOICES.get(lang, SAY_VOICES["en"]))
    rate = str(spec.get("rate") or "")
    pitch = str(spec.get("pitch") or "")
    volume = str(spec.get("volume") or "")
    key = hashlib.sha256(
        f"{voice}|{rate}|{pitch}|{volume}|{text}".encode()).hexdigest()[:32]
    cache = (Path(cache_dir) if cache_dir is not None else CACHE_DIR)
    clip = cache / f"{key}.mp3"
    try:
        if clip.is_file() and clip.stat().st_size > 0:
            return clip.read_bytes()
    except OSError:
        pass
    cache.mkdir(parents=True, exist_ok=True)
    tmp = cache / f"{key}.part"
    # Text goes through a temp file (--file), never argv: process listings
    # must not expose spoken content (pitfall: no payload material in ps).
    txt = cache / f"{key}.txt"
    txt.write_text(text, encoding="utf-8")
    env = dict(os.environ)
    edge_cmd = edge_command()
    if not edge_cmd:
        raise TtsError("edge-tts unavailable: not installed")
    cmd = [*edge_cmd, "--voice", voice, "--file", str(txt),
           "--write-media", str(tmp)]
    # A tone is an explicit triplet, never a vibe (voice_cast_design.md V2).
    if rate:
        cmd.append(f"--rate={rate}")
    if pitch:
        cmd.append(f"--pitch={pitch}")
    if volume:
        cmd.append(f"--volume={volume}")
    proxy = env.get("HTTPS_PROXY") or env.get("https_proxy")
    if proxy:
        cmd += ["--proxy", proxy]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=SYNTH_TIMEOUT, env=env)
        if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            detail = (proc.stderr or "").strip().splitlines()[-1:] or ["no output"]
            raise TtsError(f"edge-tts failed: {detail[0][:160]}")
        data = tmp.read_bytes()
        os.replace(tmp, clip)
        # keep the cache small: newest CACHE_KEEP clips
        clips = sorted(cache.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        for old in clips[:-CACHE_KEEP]:
            old.unlink(missing_ok=True)
        return data
    except subprocess.TimeoutExpired:
        raise TtsError(f"edge-tts timed out after {SYNTH_TIMEOUT}s") from None
    except OSError as e:
        raise TtsError(f"edge-tts unavailable: {type(e).__name__}") from None
    finally:
        txt.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)  # no-op after successful os.replace


def synth_local_say(text: str, lang: str, spec: dict | None = None,
                    cache_dir: str | Path | None = None) -> bytes:
    """Speak through macOS's built-in `say` (offline, no extra download).

    Returns WAV bytes. The text goes through a temp file (`-f`), never argv.
    Used by the console when edge-tts is missing or unreachable; callers set
    the matching audio/wav content type from the RIFF header.
    """
    import sys
    if not isinstance(text, str) or not text.strip():
        raise TtsError("text is required")
    if sys.platform == "win32":
        return _synth_local_sapi(text, lang, spec, cache_dir)
    if not local_say_available():
        raise TtsError("local speech engine unavailable")
    spec = spec if isinstance(spec, dict) else {}
    lang_key = str(lang or "en").split("-")[0].lower()
    say_voice = {"zh": "Tingting", "en": "Samantha", "ja": "Kyoko",
                 "ko": "Yuna"}.get(lang_key, "")
    rate = str(spec.get("rate") or "")
    key = hashlib.sha256(f"say|{say_voice}|{rate}|{text}".encode()).hexdigest()[:32]
    cache = (Path(cache_dir) if cache_dir is not None else CACHE_DIR)
    clip = cache / f"{key}.wav"
    try:
        if clip.is_file() and clip.stat().st_size > 0:
            return clip.read_bytes()
    except OSError:
        pass
    cache.mkdir(parents=True, exist_ok=True)
    txt = cache / f"{key}.say.txt"
    tmp = cache / f"{key}.part.wav"
    txt.write_text(text, encoding="utf-8")
    env = dict(os.environ)
    cmd = [shutil.which("say") or "say", "-f", str(txt), "-o", str(tmp),
           "--data-format=LEI16@22050"]
    if say_voice:
        cmd += ["-v", say_voice]
    if rate and rate.endswith("%"):
        try:
            pct = int(rate[:-1])
            # say's -r is words per minute; 180 wpm ~ default rate.
            wpm = max(80, min(400, int(180 * (1 + pct / 100.0))))
            cmd += ["-r", str(wpm)]
        except ValueError:
            pass
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=SYNTH_TIMEOUT, env=env)
        if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            detail = (proc.stderr or "").strip().splitlines()[-1:] or ["no output"]
            raise TtsError(f"local say failed: {detail[0][:160]}")
        data = tmp.read_bytes()
        if data[:4] != b"RIFF":
            raise TtsError("local say returned no wav audio")
        os.replace(tmp, clip)
        return data
    except subprocess.TimeoutExpired:
        raise TtsError(f"local say timed out after {SYNTH_TIMEOUT}s") from None
    except OSError as e:
        raise TtsError(f"local say unavailable: {type(e).__name__}") from None
    finally:
        txt.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


_SAPI_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $lang = [string]$env:AIDOG_TTS_LANG
  if ($lang) {
    $prefix = $lang.Substring(0, [Math]::Min(2, $lang.Length)).ToLower()
    $voices = @($s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo })
    $pick = $voices | Where-Object { $_.Culture.Name.ToLower().StartsWith($prefix) } | Select-Object -First 1
    if ($pick) { $s.SelectVoice($pick.Name) }
  }
} catch { }
$text = [IO.File]::ReadAllText([string]$env:AIDOG_TTS_TXT, [Text.Encoding]::UTF8)
$s.SetOutputToWaveFile([string]$env:AIDOG_TTS_WAV)
try { $s.Speak($text) } finally { $s.Dispose() }
"""


def _synth_local_sapi(text: str, lang: str, spec: dict | None = None,
                      cache_dir: str | Path | None = None) -> bytes:
    """Windows built-in System.Speech (SAPI) offline synthesis -> WAV bytes.

    The text goes through a temp file and env vars, never argv. Used by the
    console when edge-tts is absent or unreachable (network blocked / 403).
    """
    import base64
    ps = _win_sapi_command()
    if not ps:
        raise TtsError("local speech engine unavailable")
    key = hashlib.sha256(f"sapi|{lang}|{text}".encode()).hexdigest()[:32]
    cache = (Path(cache_dir) if cache_dir is not None else CACHE_DIR)
    clip = cache / f"{key}.wav"
    try:
        if clip.is_file() and clip.stat().st_size > 0:
            return clip.read_bytes()
    except OSError:
        pass
    cache.mkdir(parents=True, exist_ok=True)
    txt = cache / f"{key}.sapi.txt"
    tmp = cache / f"{key}.part.wav"
    txt.write_text(text, encoding="utf-8")
    env = dict(os.environ)
    env["AIDOG_TTS_TXT"] = str(txt)
    env["AIDOG_TTS_WAV"] = str(tmp)
    env["AIDOG_TTS_LANG"] = str(lang or "en")
    enc = base64.b64encode(_SAPI_SCRIPT.encode("utf-16-le")).decode("ascii")
    cmd = [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
           "Bypass", "-EncodedCommand", enc]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=SYNTH_TIMEOUT, env=env)
        if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            detail = (proc.stderr or "").strip().splitlines()[-1:] or ["no output"]
            raise TtsError(f"local sapi failed: {detail[0][:160]}")
        data = tmp.read_bytes()
        if data[:4] != b"RIFF":
            raise TtsError("local sapi returned no wav audio")
        os.replace(tmp, clip)
        return data
    except subprocess.TimeoutExpired:
        raise TtsError(f"local sapi timed out after {SYNTH_TIMEOUT}s") from None
    except OSError as e:
        raise TtsError(f"local sapi unavailable: {type(e).__name__}") from None
    finally:
        txt.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)


# --------------------------------------------------------- mp3 duration ----
# Layer III frame tables (ISO 11172-3 / 13818-3). Index 0 means "free
# format" and index 15 "reserved" — both unparseable here.
_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224,
                256, 320)
_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144,
                160)
_SAMPLERATES = {3: (44100, 48000, 32000),      # MPEG 1
                2: (22050, 24000, 16000),      # MPEG 2
                0: (11025, 12000, 8000)}       # MPEG 2.5


def _id3_len(data: bytes) -> int:
    """Bytes of an ID3v2 tag in front of the first audio frame (0 if none)."""
    if len(data) < 10 or data[:3] != b"ID3":
        return 0
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    footer = 10 if data[5] & 0x10 else 0
    return 10 + size + footer


def _frame(data: bytes, i: int) -> tuple[int, float] | None:
    """(frame_length_bytes, seconds) for the Layer III frame at `i`."""
    if i + 4 > len(data) or data[i] != 0xFF or data[i + 1] & 0xE0 != 0xE0:
        return None
    version = (data[i + 1] >> 3) & 0x03
    layer = (data[i + 1] >> 1) & 0x03
    if version == 1 or layer != 1 or version not in _SAMPLERATES:
        return None                     # reserved version, or not Layer III
    br_index = (data[i + 2] >> 4) & 0x0F
    sr_index = (data[i + 2] >> 2) & 0x03
    if br_index in (0, 15) or sr_index == 3:
        return None
    table = _BITRATES_V1 if version == 3 else _BITRATES_V2
    bitrate = table[br_index] * 1000
    samplerate = _SAMPLERATES[version][sr_index]
    padding = (data[i + 2] >> 1) & 0x01
    # Layer III: 1152 samples per frame on MPEG 1, 576 on MPEG 2/2.5 — which
    # is exactly why the length coefficient differs (144 vs 72).
    if version == 3:
        length = (144 * bitrate) // samplerate + padding
        samples = 1152
    else:
        length = (72 * bitrate) // samplerate + padding
        samples = 576
    if length < 4:
        return None
    return length, samples / samplerate


def mp3_seconds(data: bytes) -> float | None:
    """Duration of an MPEG Layer III stream from its frame headers.

    Returns None when the stream cannot be walked (not mp3, corrupt, empty):
    an unknown duration is omitted from the Telegram call rather than guessed
    — a wrong length in the client is worse than no length.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        return None
    blob = bytes(data)
    i = _id3_len(blob)
    total = 0.0
    frames = 0
    while i + 4 <= len(blob):
        got = _frame(blob, i)
        if got is None:
            if frames == 0:
                return None             # no audio frame at all
            break                       # trailing tag/junk: keep what we have
        length, seconds = got
        total += seconds
        frames += 1
        i += length
    return round(total, 3) if frames else None
