"""Streaming PCM voice input (SSOT E-VOICE-1).

Receives 16 kHz mono signed-16-bit little-endian PCM frames, runs a small
energy VAD with pre-roll, emits periodic partial transcripts and a final
transcript when the speaker pauses (or the max segment length is reached).
The caller injects the transcribe function (normally mycore.stt.transcribe)
so this module stays deterministic and testable without audio devices.

English source. No raw audio is persisted; buffers live in memory only.
"""
from __future__ import annotations

import array
import io
import math
import struct
import time
import wave

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2  # 640 bytes (320 int16 samples)


def meaningful_text(text: str) -> bool:
    """True when STT produced a usable utterance, not just punctuation/noise.

    The streaming loop can emit "." / punctuation / a single stray letter
    from a cough or TTS tail; sending those to the model made it answer
    nonsense. One CJK character can be a real command (stop/draw), but Latin
    needs at least two letters/digits.
    """
    raw = str(text or "").strip()
    if not raw:
        return False
    letters = [c for c in raw if c.isalnum()]
    if not letters:
        return False
    if any("\u3400" <= c <= "\u9fff" for c in letters):
        return True
    return len(letters) >= 2


def stream_for_noise_level(level: object, transcribe_fn=None, *,
                           now=None) -> "PcmStream":
    """Build a PcmStream from the 0..100 noise-reduction preference.

    Higher levels raise the noise gate and lengthen endpointing so steady
    room noise does not open or close a speech segment; lower levels are
    more sensitive for quiet environments.
    """
    try:
        lv = int(level)
    except (TypeError, ValueError):
        lv = 50
    lv = max(0, min(100, lv))
    return PcmStream(
        transcribe_fn=transcribe_fn,
        now=now,
        vad_rms=round(0.005 + lv * 0.00025, 5),
        min_speech_ms=int(80 + lv * 0.8),
        silence_ms=int(200 + lv * 0.8),
        partial_interval_ms=int(220 + lv * 0.6),
    )


class PcmStream:
    """Endpointing + partial/final transcript producer for one voice socket."""

    def __init__(self, transcribe_fn=None, *, now=None,
                 vad_rms: float = 0.014,
                 silence_ms: int = 240,
                 min_speech_ms: int = 120,
                 max_segment_ms: int = 4200,
                 partial_interval_ms: int = 220,
                 pre_roll_ms: int = 160):
        self.transcribe_fn = transcribe_fn
        self._now = now or time.time
        self.vad_rms = float(vad_rms)
        self._noise_floor = 0.0
        self.silence_ms = int(silence_ms)
        self.min_speech_ms = int(min_speech_ms)
        self.max_segment_ms = int(max_segment_ms)
        self.partial_interval_ms = int(partial_interval_ms)
        self.pre_roll_frames = max(0, int(pre_roll_ms) // FRAME_MS)
        self._pending = bytearray()
        self._pre = []          # recent frames kept as pre-roll
        self._segment = []      # frames in the current speech segment
        self._speech_ms = 0
        self._silence_ms = 0
        self._speech = False
        self._partial_ms = 0
        self._last_partial = ""
        self._events = []
        self._speech_started_ts = None
        self._last_voice_ts = None
        self._first_partial_ms = None

    # ------------------------------------------------------------- helpers --
    def _rms(self, frame: bytes) -> float:
        try:
            arr = array.array("h")
            arr.frombytes(frame)
            if not len(arr):
                return 0.0
            total = 0.0
            for v in arr:
                total += float(v) * float(v)
            return math.sqrt(total / len(arr)) / 32768.0
        except Exception:
            return 0.0

    def _wav(self, frames: list[bytes]) -> bytes:
        raw = b"".join(frames)
        try:
            arr = array.array("h")
            arr.frombytes(raw)
            peak = max((abs(v) for v in arr), default=0)
            gain = min(8.0, 0.85 * 32767.0 / peak) if peak > 16 else 1.0
            if gain != 1.0:
                arr = array.array("h", (max(-32768, min(32767, int(v * gain)))
                                        for v in arr))
                raw = arr.tobytes()
        except Exception:
            pass
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(raw)
        return buf.getvalue()

    def _transcribe(self, frames: list[bytes]) -> str:
        if not frames or not self.transcribe_fn:
            return ""
        try:
            doc = self.transcribe_fn(self._wav(frames))
        except Exception:
            return ""
        if isinstance(doc, dict):
            return str(doc.get("text") or "").strip()
        return str(doc or "").strip()

    def _reset_segment(self):
        self._segment = []
        self._pre = []
        self._speech_ms = 0
        self._silence_ms = 0
        self._speech = False
        self._started_emitted = False
        self._partial_ms = 0
        self._last_partial = ""
        self._speech_started_ts = None
        self._last_voice_ts = None
        self._first_partial_ms = None

    # -------------------------------------------------------------- stream --
    def feed(self, pcm: bytes) -> list[dict]:
        if not pcm:
            return []
        self._pending.extend(pcm)
        out: list[dict] = []
        while len(self._pending) >= FRAME_BYTES:
            frame = bytes(self._pending[:FRAME_BYTES])
            del self._pending[:FRAME_BYTES]
            out.extend(self._process_frame(frame))
        return out

    def _process_frame(self, frame: bytes) -> list[dict]:
        out: list[dict] = []
        rms = self._rms(frame)
        # Adaptive noise floor: steady room noise (fans, AC, distant media)
        # raises the threshold instead of triggering speech forever.
        if not self._speech:
            if self._noise_floor <= 0.0:
                self._noise_floor = min(rms, self.vad_rms * 0.8)
            else:
                self._noise_floor = (0.97 * self._noise_floor
                                     + 0.03 * min(rms, self._noise_floor * 4.0 + 0.002))
        threshold = max(self.vad_rms, self._noise_floor * 2.3)
        if self._speech:
            threshold = max(self.vad_rms * 0.65, self._noise_floor * 1.5)
        voiced = rms >= threshold
        if not self._speech:
            if not voiced:
                if self.pre_roll_frames:
                    self._pre.append(frame)
                    if len(self._pre) > self.pre_roll_frames:
                        self._pre.pop(0)
                return out
            self._speech = True
            self._segment = list(self._pre) + [frame]
            self._pre = []
            self._speech_ms = FRAME_MS
            self._silence_ms = 0
            self._partial_ms = 0
            self._last_partial = ""
            self._speech_started_ts = self._now()
            self._last_voice_ts = self._speech_started_ts
            self._first_partial_ms = None
            self._started_emitted = False
            return out
        self._segment.append(frame)
        if voiced:
            self._speech_ms += FRAME_MS
            self._silence_ms = 0
            self._last_voice_ts = self._now()
        else:
            self._silence_ms += FRAME_MS
        self._partial_ms += FRAME_MS
        if not self._started_emitted and self._speech_ms >= self.min_speech_ms:
            self._started_emitted = True
            out.append({"type": "speech_start",
                        "data": {"rms": round(rms, 5),
                                 "after_ms": self._speech_ms}})
        if (self._speech_ms >= self.min_speech_ms
                and self._partial_ms >= self.partial_interval_ms):
            self._partial_ms = 0
            text = self._transcribe(self._segment)
            if text and meaningful_text(text) and text != self._last_partial:
                self._last_partial = text
                pdata = {"speech_ms": self._speech_ms}
                if self._first_partial_ms is None and self._speech_started_ts:
                    self._first_partial_ms = round(
                        max(0.0, (self._now() - self._speech_started_ts) * 1000.0), 1)
                    pdata["first_partial_ms"] = self._first_partial_ms
                out.append({"type": "partial", "text": text, "data": pdata})
        end_by_silence = (self._silence_ms >= self.silence_ms
                          and self._speech_ms >= self.min_speech_ms)
        end_by_length = self._speech_ms >= self.max_segment_ms
        if end_by_silence or end_by_length:
            out.extend(self._finalize())
        return out

    def _finalize(self) -> list[dict]:
        if not self._speech or self._speech_ms < self.min_speech_ms:
            self._reset_segment()
            return []
        t0 = self._now()
        endpoint_ms = round(max(0.0, (t0 - (self._last_voice_ts or t0)) * 1000.0), 1)
        text = self._transcribe(self._segment) or self._last_partial
        t1 = self._now()
        final_ms = round(max(0.0, (t1 - t0) * 1000.0), 1)
        first_partial_ms = self._first_partial_ms
        self._reset_segment()
        if not text or not meaningful_text(text):
            return []
        data = {"source": "stream", "endpoint_ms": endpoint_ms,
                "stt_ms": final_ms}
        if first_partial_ms is not None:
            data["first_partial_ms"] = first_partial_ms
        return [{"type": "final", "text": text, "data": data}]

    def flush(self) -> list[dict]:
        if self._pending:
            # process a tail shorter than a full 20ms frame as one padded frame
            tail = bytes(self._pending)
            self._pending.clear()
            if tail:
                pad = FRAME_BYTES - len(tail)
                self._pending.extend(tail + b"\x00" * pad)
                self._process_frame(bytes(self._pending[:FRAME_BYTES]))
                self._pending.clear()
        return self._finalize()
