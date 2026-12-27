"""mycore.media — FFmpeg video pipeline with honest dependency checks (P0).

Turns local still images, an optional narration audio track and optional
subtitles into an MP4, then verifies the result with ffprobe (or, when
ffprobe is missing, verifies the container header and says so plainly).

Dependency policy (SSOT §14.3 / §15.2): the machine's own ffmpeg/ffprobe are
used when present; nothing is downloaded or bundled. A missing binary is a
named refusal, never a fabricated success. Environment overrides
AIDOG_FFMPEG / AIDOG_FFPROBE are authoritative: a set-but-missing override
fails loudly instead of silently falling back.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
SUBTITLE_SUFFIXES = (".srt", ".ass", ".vtt")
AUDIO_SUFFIXES = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac")
MAX_IMAGES = 100
MAX_SECONDS_PER_IMAGE = 60.0


class MediaError(Exception):
    """A refusal/failure shown verbatim to the caller."""


def _resolve(env_name: str, names: tuple[str, ...]) -> tuple[str | None, str]:
    """Return (path, reason). Explicit env override wins and fails loudly."""
    env = os.environ.get(env_name, "").strip()
    if env:
        p = Path(env)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p), ""
        return None, f"${env_name} points at a missing or non-executable file"
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit, ""
    return None, f"not found in PATH ({'/'.join(names)})"


def detect() -> dict:
    ffmpeg, why_f = _resolve("AIDOG_FFMPEG", ("ffmpeg",))
    ffprobe, why_p = _resolve("AIDOG_FFPROBE", ("ffprobe",))
    return {"available": bool(ffmpeg), "ffmpeg": ffmpeg or "",
            "ffprobe": ffprobe or "", "ffmpeg_reason": why_f,
            "ffprobe_reason": why_p}


def _require_ffmpeg() -> str:
    ffmpeg, why = _resolve("AIDOG_FFMPEG", ("ffmpeg",))
    if not ffmpeg:
        raise MediaError("ffmpeg is missing: " + why
                         + " — install ffmpeg locally (no download was attempted)")
    return ffmpeg


def _run(cmd: list[str], timeout: float = 300.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {int(timeout)}s"
    except OSError as e:
        return 127, "", f"{type(e).__name__}: {e}"
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def _probe_json(path: Path, runner=None, timeout: float = 30.0) -> dict:
    ffprobe, why = _resolve("AIDOG_FFPROBE", ("ffprobe",))
    if not ffprobe:
        raise MediaError("ffprobe is missing: " + why)
    cmd = [ffprobe, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", str(path)]
    if runner is None:
        rc, out, err = _run(cmd, timeout=timeout)
    else:
        rc, out, err = runner(cmd, timeout)
    if rc != 0:
        tail = (err or "").strip().splitlines()[-1:] or ["no message"]
        raise MediaError(f"ffprobe failed (exit {rc}): {tail[0][:160]}")
    try:
        doc = json.loads(out or "{}")
    except ValueError:
        raise MediaError("ffprobe did not return JSON") from None
    if not isinstance(doc, dict):
        raise MediaError("ffprobe returned an unexpected shape")
    return doc


def probe(path: str | Path, *, runner=None) -> dict:
    """Measured facts of a media file via ffprobe."""
    p = Path(path)
    if not p.is_file():
        raise MediaError(f"media file not found: {p.name}")
    if p.stat().st_size <= 0:
        raise MediaError(f"media file is empty: {p.name}")
    doc = _probe_json(p, runner=runner)
    fmt = doc.get("format") if isinstance(doc.get("format"), dict) else {}
    streams_raw = doc.get("streams") if isinstance(doc.get("streams"), list) else []
    streams = []
    for s in streams_raw:
        if isinstance(s, dict):
            streams.append({"type": s.get("codec_type") or "",
                            "codec": s.get("codec_name") or "",
                            "duration": s.get("duration") or ""})
    try:
        duration = float(fmt.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    try:
        size = int(fmt.get("size") or p.stat().st_size)
    except (TypeError, ValueError):
        size = p.stat().st_size
    return {"ok": True, "path": str(p), "bytes": size,
            "duration": duration, "format": str(fmt.get("format_name") or ""),
            "streams": streams,
            "video": any(s["type"] == "video" for s in streams),
            "audio": any(s["type"] == "audio" for s in streams),
            "subtitle": any(s["type"] == "subtitle" for s in streams)}


def _mp4_header_ok(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            head = fh.read(64)
    except OSError:
        return False
    return b"ftyp" in head[:32]


def _audio_duration(path: Path) -> float | None:
    try:
        return float(probe(path, runner=None).get("duration") or 0) or None
    except MediaError:
        return None


def _synth_narration(text: str, lang: str) -> Path:
    """Optional TTS narration through the product's existing speech layer."""
    from . import tts  # local import: keep media importable alone
    text = str(text or "").strip()
    if not text:
        raise MediaError("narration_text is empty")
    if not tts.engine_available():
        raise MediaError("no speech engine available for narration_text "
                         "(install edge-tts or run on macOS with say)")
    tmp_dir = Path(tempfile.mkdtemp(prefix="aidog-narr-"))
    try:
        if tts.edge_command():
            data = tts.synth_edge(text, lang or "en", cache_dir=tmp_dir)
            out = tmp_dir / "narration.mp3"
        else:
            data = tts.synth_local_say(text, lang or "en", cache_dir=tmp_dir)
            out = tmp_dir / "narration.wav"
        out.write_bytes(data)
        return out
    except tts.TtsError as e:
        raise MediaError(f"narration failed: {e}") from None


def make_video(images: object, out: str | Path, *, audio: str | None = None,
               subtitles: str | None = None, narration_text: str | None = None,
               lang: str = "en", seconds_per_image: float = 3.0,
               width: int = 1280, height: int = 720, fps: int = 25,
               runner=None, prober=None) -> dict:
    """Compose images (+ optional audio/subtitles) into a verified MP4."""
    ffmpeg = _require_ffmpeg()
    if not isinstance(images, (list, tuple)) or not images:
        raise MediaError("images must be a non-empty list of file paths")
    if len(images) > MAX_IMAGES:
        raise MediaError(f"at most {MAX_IMAGES} images per video")
    img_paths: list[Path] = []
    for raw in images:
        p = Path(str(raw))
        if not p.is_file():
            raise MediaError(f"image not found: {p.name}")
        if p.suffix.lower() not in IMAGE_SUFFIXES:
            raise MediaError(f"unsupported image type: {p.suffix or '(none)'}")
        img_paths.append(p)
    if audio and narration_text:
        raise MediaError("give audio or narration_text, not both")
    if isinstance(seconds_per_image, bool) \
            or not isinstance(seconds_per_image, (int, float)) \
            or not 0.2 <= float(seconds_per_image) <= MAX_SECONDS_PER_IMAGE:
        raise MediaError(f"seconds_per_image must be 0.2..{MAX_SECONDS_PER_IMAGE}")
    if isinstance(width, bool) or isinstance(height, bool) \
            or not (isinstance(width, int) and isinstance(height, int)
                    and 160 <= width <= 3840 and 120 <= height <= 2160):
        raise MediaError("width/height must be integers in 160..3840 / 120..2160")
    if isinstance(fps, bool) or not isinstance(fps, int) or not 5 <= fps <= 60:
        raise MediaError("fps must be an integer in 5..60")
    out = Path(out)
    if out.suffix.lower() != ".mp4":
        raise MediaError("output path must end with .mp4")
    if out.exists() and out.is_dir():
        raise MediaError("output path is a directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    audio_path: Path | None = None
    if audio:
        audio_path = Path(str(audio))
        if not audio_path.is_file():
            raise MediaError(f"audio file not found: {audio_path.name}")
        if audio_path.suffix.lower() not in AUDIO_SUFFIXES:
            raise MediaError("unsupported audio type: "
                             + (audio_path.suffix or "(none)"))
    cleanup: list[Path] = []
    if narration_text:
        try:
            audio_path = _synth_narration(narration_text, lang)
            cleanup.append(audio_path.parent)
        except MediaError:
            raise
    sub_path: Path | None = None
    if subtitles:
        sub_path = Path(str(subtitles))
        if not sub_path.is_file():
            raise MediaError(f"subtitles file not found: {sub_path.name}")
        if sub_path.suffix.lower() not in SUBTITLE_SUFFIXES:
            raise MediaError("unsupported subtitle type: "
                             + (sub_path.suffix or "(none)"))
    work = Path(tempfile.mkdtemp(prefix="aidog-media-"))
    try:
        durations = [float(seconds_per_image)] * len(img_paths)
        if audio_path is not None:
            adur = _audio_duration(audio_path)
            if adur and adur > sum(durations):
                durations[-1] += adur - sum(durations)
        lines: list[str] = []
        for p, dur in zip(img_paths, durations):
            esc = str(p.resolve()).replace("'", "'\\''")
            lines.append(f"file '{esc}'")
            lines.append(f"duration {dur:.3f}")
        esc = str(img_paths[-1].resolve()).replace("'", "'\\''")
        lines.append(f"file '{esc}'")
        concat = work / "slides.txt"
        concat.write_text("\n".join(lines) + "\n", encoding="utf-8")
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", str(concat)]
        if audio_path is not None:
            cmd += ["-i", str(audio_path)]
        if sub_path is not None:
            cmd += ["-i", str(sub_path)]
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
              f"fps={fps},format=yuv420p")
        cmd += ["-map", "0:v:0", "-vf", vf, "-c:v", "libx264",
                "-pix_fmt", "yuv420p"]
        if audio_path is not None:
            a_idx = 1
            cmd += ["-map", f"{a_idx}:a:0", "-c:a", "aac", "-b:a", "128k"]
        if sub_path is not None:
            s_idx = 2 if audio_path is not None else 1
            cmd += ["-map", f"{s_idx}:s:0", "-c:s", "mov_text"]
        cmd += ["-movflags", "+faststart", str(out)]
        if runner is None:
            rc, _stdout, stderr = _run(cmd, timeout=420.0)
        else:
            rc, _stdout, stderr = runner(cmd, 420.0)
        if rc != 0:
            tail = (stderr or "").strip().splitlines()[-1:] or ["no message"]
            raise MediaError(f"ffmpeg failed (exit {rc}): {tail[0][:200]}")
        if not out.is_file() or out.stat().st_size <= 0:
            raise MediaError("ffmpeg reported success but wrote no output")
        verify_media(out, expect_audio=audio_path is not None,
                     expect_subtitles=sub_path is not None,
                     prober=prober)
        expected = round(sum(durations), 2)
        info = {"path": str(out), "bytes": out.stat().st_size,
                "images": len(img_paths), "expected_duration": expected,
                "audio": audio_path is not None,
                "subtitles": sub_path is not None}
        try:
            facts = probe(out, runner=prober) if prober is not None \
                else probe(out)
            info["duration"] = facts.get("duration")
            info["video_codec"] = next(
                (s["codec"] for s in facts["streams"] if s["type"] == "video"), "")
            info["verified"] = "ffprobe"
        except MediaError:
            info["verified"] = "container-header"
            info["notes"] = "ffprobe unavailable; duration not measured"
        return {"ok": True, **info}
    finally:
        shutil.rmtree(work, ignore_errors=True)
        for d in cleanup:
            shutil.rmtree(d, ignore_errors=True)


def verify_media(path: str | Path, *, expect_audio: bool = False,
                 expect_subtitles: bool = False, expect_video: bool = True,
                 min_bytes: int = 1, prober=None) -> dict:
    """Validate an MP4 via ffprobe; fall back to container header honestly."""
    p = Path(path)
    if not p.is_file():
        raise MediaError(f"media file not found: {p.name}")
    size = p.stat().st_size
    if size < max(1, int(min_bytes)):
        raise MediaError(f"media file is too small ({size} bytes)")
    try:
        facts = probe(p, runner=prober)
    except MediaError as e:
        if "ffprobe is missing" not in str(e):
            raise
        if not _mp4_header_ok(p):
            raise MediaError("output is not a recognised MP4 container") from None
        return {"ok": True, "verified": "container-header", "bytes": size,
                "duration": None,
                "notes": "ffprobe missing; only the container header was checked"}
    if expect_video and not facts["video"]:
        raise MediaError("output has no video stream")
    if expect_audio and not facts["audio"]:
        raise MediaError("output has no audio stream")
    if expect_subtitles and not facts["subtitle"]:
        raise MediaError("output has no subtitle stream")
    if facts["duration"] <= 0:
        raise MediaError("output reports a non-positive duration")
    return {"ok": True, "verified": "ffprobe", **facts}
