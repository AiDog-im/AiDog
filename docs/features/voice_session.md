# Voice Session (console wake word + Telegram voice notes)

Status: shipped in car 4c (`mycore/stt.py`, console `web/static/app.js` voice
session, `mycore/service.py::_handle_voice`; settings keys in
`web/server.py`). Companion pages: [voice_announcements.md](voice_announcements.md)
(the advisory speech chain), [tts_engines.md](tts_engines.md) (what speaks the
reply), [capabilities.md](capabilities.md) (the `media` block).

Speech-to-text is **fully local** (faster-whisper, weights in the HuggingFace
cache): audio never leaves this machine for transcription. The wake word is
**phrase matching over STT output**, not an acoustic wake model — see §5 for
what that honestly means.

## 1. Console session — the timing chain

```
mic button (Chat view · VOICE SESSION card)
  → getUserMedia + MediaRecorder, one self-contained segment every 2.5 s
  → POST /api/stt (raw audio bytes, local contract — no bearer)
  → wake phase: normalized phrase match against settings.media.wake_phrases
      miss → keep listening (live transcript shown, nothing sent)
      hit  → beep(880 Hz), phase = "cmd", command window opens
  → cmd phase: further segments append words (max 10 s; an EMPTY segment
    ends the command early — silence means "done talking")
  → auto-fill chatInput + chatSend (same streamed turn as typed chat)
  → wait for the reply (≤ 120 s), take the FIRST 200 chars of the last
    assistant bubble → POST /api/say → played (browser speechSynthesis
    fallback — same honest chain as voice_announcements.md §2)
```

Constants: segment cycle 2 500 ms, command window 10 000 ms, reply wait
120 000 ms, spoken reply truncated at `SAY_MAX_CHARS` (200). Wake matching
normalizes both sides (lowercase, punctuation/symbols → spaces, collapsed
whitespace) and uses substring containment, so "hey aidog, what's up" and
"HEY AIDOG!" both hit. Phrases come from `settings.media.wake_phrases`
(comma-separated in the MEDIA card); with an empty/absent setting the
front end falls back to the built-in bilingual defaults.

Every failure shows its real reason and stops honestly: no MediaRecorder →
"cannot record audio"; mic denied → "microphone access denied"; server STT
unavailable → session refuses to start; a 503/413/415/403 from `/api/stt`
stops the loop instead of silently retrying forever.

## 2. `POST /api/stt` — the local contract

Same family as `/api/say`'s tokenless `edge` leg: **no bearer** (loopback
console feature), guarded by Origin + rate limit + size caps. (Only
`/api/say`'s `byok` engine needs the WEB_TOKEN Bearer — it spends the
owner's TTS credential; the STT leg spends none.) The body IS the audio — it
runs on its own `STT_MAX_BODY` budget, not the JSON `MAX_BODY`.

| Leg | Answer |
|---|---|
| `Content-Type` not `audio/*` | 415 (names the accepted audio types) |
| `Origin` present and not loopback | 403 |
| empty / bad content-length | 400 |
| body > **2 000 000 bytes** | 413 |
| > **30 transcriptions per sliding minute** | 429 + `Retry-After` (window shared with neither `/api/say` nor anything else) |
| STT module/weights absent | 503 (real reason, never a fake transcript) |
| undecodable / empty audio (`SttError`) | 422 with the sanitized reason (≤160 chars) |
| decoded audio > **60 s** | 422 (`audio too long`) |
| success | `200 {"text", "language", "duration"}` |

Model selection: `settings.media.stt_model` ∈ `tiny | base | small`
(default `base`), validated by the settings partition. The model lazy-loads
as a per-size singleton — **the first transcription after a restart pays the
load** (measured on the dev host: tiny ≈0.7 s, base ≈1.6 s, small ≈4.9 s to
load; a short clip then transcribes in well under a second on tiny/base, ~1.3 s
on small). Subsequent segments reuse the loaded model.

Decode chain (in `mycore/stt.py`): `av.open(BytesIO)` → `AudioResampler`
to s16 mono 16 kHz → float32/32768 → `transcribe(beam_size=1)`. We decode
the container ourselves because upstream `decode_audio` is incompatible with
the installed `av` major version — the failure it avoids is documented in the
module docstring. Verified in practice on mp3, ogg-opus (Telegram) and
webm-opus (browser MediaRecorder).

## 3. Telegram voice notes

A `voice`/`audio` attachment with no usable text enters the pipeline as
**just another input method** — same command dispatch, same session-key
rule, same single reply. Since 0.5.86 a round **`video_note`** rides the
same path end to end — its mp4 carries an audio track and the decoder picks
the audio stream, so `stt.py` needed no change:

1. duration check against metadata first: > **60 s** → honest locale line
   `voice.stt.tooLong` (nothing downloaded);
2. `getFile` → size check: > **5 MB** → `voice.stt.failed`
   ("file too large"), rejected **before** downloading. Both field names
   count — `getFile`'s `file_size` and the update blob's `byte_size` (what
   a video note carries) — and with no size reported anywhere the check
   steps aside rather than inventing a number;
3. binary download (its own bytes seam — the text transport decodes UTF-8
   and cannot carry audio; bounded at 5 MB + 1);
4. `stt.transcribe(...)` → empty transcript → `voice.stt.empty`;
   exception → `voice.stt.failed` with a scrubbed reason;
5. non-empty text → the exact typed-text path → **text reply** (this car
   ships no voice replies on Telegram).

Logs carry `chat/ms/lang/chars` only — never transcript content, never a
URL (the download/getFile URLs embed the bot token; the TG error path
sanitizes). Honest note: the TG leg calls `transcribe()` with its default
model, while the console honors `settings.media.stt_model`.

## 4. Configuration

`web/settings.json` → `media` block (validated by `POST /api/settings`,
illegal writes answer 400 with the exact key and change nothing on disk):

| key | type | default | meaning |
|---|---|---|---|
| `stt_model` | `tiny\|base\|small` | `base` | console STT model (precision vs. first-load latency) |
| `wake_phrases` | list, ≤ 3 items, each ≤ 64 chars, single-line | `["hey aidog"]` (English by default; add your own — e.g. a Chinese wake phrase — in Settings > Media) | phrases that open the command window |

No credential slot exists for this feature — local STT needs none
(zero-key by construction). The console MEDIA card edits both keys.

## 5. Honest boundaries

- **Wake word = STT phrase matching, not an acoustic wake model.** While the
  mic is on, every 2.5 s segment is transcribed (locally) and matched — so
  false accepts are possible and detection quality equals the STT model's;
  false *misses* are the real observed case — the E2E proved whisper renders
  the default "hey aidog" as "hey a dog", so a literal settings phrase may not
  match. Tune `wake_phrases` to what the model actually renders (the E2E
  reports this gap as a finding instead of papering over it).
- **Browser preconditions**: `getUserMedia` + `MediaRecorder` support, mic
  permission, and a loopback origin (media APIs are unavailable on
  `about:blank`-style origins). Each of these fails with its own message.
- **Serial transcription**: segments are strictly sequential (one in-flight
  request; a pending segment skips the tick) — no parallel decode queue, so
  the 30/min budget is never burst by the client itself.
- **Always-on while toggled**: listening runs only between MIC-on and
  STOP; nothing listens when the card is idle.
- **TG replies are text**: voice-in is implemented, voice-out on Telegram is
  out of scope for this car (console replies are spoken — §1).
- **Model availability**: with weights absent (offline host, missing cache)
  `/api/stt` answers 503 and the console says so — never a fabricated
  transcript.

## 6. Verification (what actually exercises this)

- **Core suite** (`mycore/tests/run.py`): STT structure legs (sine fixture —
  decode+transcribe contract, invalid model / empty / junk → `SttError`,
  availability probe), TG media legs (getFile payload, bytes seam, bounds,
  token sentinel never surfaces), service media legs (voice note → same text
  path, photo drain ordering — offline via injected transports).
- **Web smoke** (`tests/web_console_p3.py`): the full `/api/stt` guard matrix
  (415/400/403/413), live transcription of a synthesized clip →
  `200 text+duration`, the 429 window leg (kept last by design), `media`
  settings validation (each illegal key → 400 + exact reason + byte-identical
  settings), and the `media` capability block's zero-credential assertion.
- **E2E** (`tmp/e2e_car4c.py`, tmp harness): real edge-tts synthesis →
  `/api/stt` → key words present (the ASR's "a dog" rendering of "aidog"
  is tolerated, not asserted); a 61 s fixture refused with 422 + honest
  reason; a wake utterance matched through a replica of the console matcher
  driven by **settings** phrases (with a negative control, and the default-
  phrase/ASR gap printed as a finding); an optional Playwright leg with
  fake-mic flags records the wake audio in-page and POSTs the real
  MediaRecorder blob (missing tooling degrades to SKIP, never FAIL).
  Settings and `secrets.env` are snapshotted and restored byte-for-byte,
  smoke re-run green at the end.

## Full-duplex polish (v0.5.230)

- The desktop voice loop now streams model deltas (`delta` voice-session
  events) and speaks complete sentences as they arrive (TTS prefetched per
  sentence), so first audio starts before the full answer is finished.
- Barge-in while an answer plays keeps the interrupting microphone stream:
  the same recorder rolls ~500 ms of pre-roll and becomes the next listening
  session, so the first words spoken over the answer are not lost. A spoken
  sentence finished while the previous turn is winding down is queued and
  sent automatically.
- Still the same free local chain: `/api/stt` + `/api/say` + configured
  model; no WebRTC/LiveKit dependency required.

- Thinking-phase barge (v0.5.234): while the model is still working and no
  answer audio is playing, a light echo-cancelled microphone monitor runs;
  speaking over it adopts the SAME live stream/recorder as the next listening
  turn and interrupts the running model turn (`barge_in`), closing the gap
  between speaking-stage barge and a true continuous conversation.


## Local latency samples (SSOT Phase A, E-VOICE-3, 2026-12-29)

`VoiceSession` now keeps compact, content-free timing samples exposed in
`events_since()` / `snapshot()` under `metrics`:

- `turns`: accepted transcripts in this session;
- `barge_count`: number of barge-ins;
- `last` / `samples` (newest 20): `first_delta_ms` (transcript to first
  model delta), `first_sentence_ms` when a sentence event arrives,
  `reply_ms` (transcript to reply), `total_ms` (transcript to reply/stop),
  and `barge_after_output_ms` (last model output to barge call).

No prompt text, audio, user words or credentials are stored in metrics;
timings use the session's injected clock so tests are deterministic. The
existing streaming voice test now also asserts the metric fields without
adding a new check.

## Compact approval bubble wording (SSOT Phase A, E-UX-5)

The HUD note card uses shorter plain language: title `One thing needs your
OK`, primary button `Review` (`去确认`), gate line `Waiting for your OK.`
and budget line `Daily limit reached — waiting for you.` — one sentence, one
clear next button, no internal gate wording.


## SSE stream skeleton (SSOT Phase A, E-VOICE-1, 2026-12-29)

`GET /api/voice/stream?id=<session>&since=<seq>&max_ms=<100..30000>` is the
Bearer-gated streaming tail of a voice session:

- starts with `event: session` carrying `{session_id, state, metrics}`, then
  emits each stored session event (`progress`, `delta`, `sentence`, `reply`,
  `speak`, `state`, `approval_*`, `interrupted`, `stopped`, `error`, `closed`)
  as its own SSE frame with `{seq, ts, data}`;
- keeps a 5-second `event: keepalive` comment frame while quiet, ends on a
  terminal event (`reply`/`error`/`stopped`/`closed`) or when `max_ms`
  expires; unknown session -> 404, missing Bearer -> 401, bad integers -> 400;
- no new audio model or provider: input still uses the existing POST actions
  and `/api/stt` + `/api/say` (the client streaming loop lands in Phase B).
- Smoke coverage: `tests/web_console_p3.py` checks the SSE content type and
  `session` frame for a real started session, and the no-Bearer 401
  (smoke gate 1358/1358).


## Full-duplex streaming voice client (Phase B, E-VOICE-1/2/3, 2026-12-29)

The console MIC control now uses a streaming loop instead of the old
wake-phrase capture:
- `POST /api/voice/session {action:start}` opens a server session;
  `GET /api/voice/stream?id=&since=&max_ms=` is consumed with `fetch` +
  `ReadableStream` (Bearer header; no EventSource cookie limitation) and
  reconnects while the mic is on, tracking the last event seq.
- Short local MediaRecorder segments (about 1 s) go to `/api/stt` as partial
  input; non-empty text is shown in `#vsLive`, appended to the current
  utterance and sent as one final `transcript` after punctuation or a short
  silence. While the model is thinking, new speech is sent as `steer`.
- SSE `sentence` events (or the final `reply` when no sentences arrived) are
  queued to `POST /api/say` and played in order; playback end sends
  `reply_done`.
- Speaking over playback pauses/clears the TTS queue, sends `barge_in` and
  returns to listening. Tapping MIC again closes the session and stops the
  recorder/stream/audio. Failures show short plain messages.

Tests: `test_voice_streaming_loop` VF-1…VF-4 (session+SSE start, partial-to-
final transcript + SSE reply TTS, barge-in while speaking, close + zero page
errors; frontend gate 1536/1536).


## Background listening toggle and privacy badge (SSOT Phase C, E-SKY-5)

The voice card now has a **Listen in background** checkbox (`#vsBgListen`)
persisted in localStorage `aidog_bg_listen`:
- enabling it starts the streaming voice session and shows the red privacy
  badge "Background listening on — mic is open" (`#vsBgBadge`);
- the badge is visible only while the preference is on AND the mic session is
  active;
- tapping MIC while background listening is on stops the session, unchecks
  the box, hides the badge and clears the stored preference (an explicit
  mic-off always wins);
- keyboard Space mute / Esc stop continue to work as before and re-sync the
  badge.
Keys `voice.bg.label/on` added (packs 4002). Frontend `test_bg_listen`
BG-1…BG-3 passed (frontend gate 1536/1536).

## SSOT P2: streaming PCM WebSocket + AudioWorklet capture (2026-12-31)

- New `mycore/voice_stream.py` implements memory-only 16 kHz s16le PCM buffering, energy VAD with pre-roll, partial transcript intervals, silence endpointing, max-segment finalization and WAV encoding for the injected local STT function.
- New `web/static/voice-worklet.js` captures mono PCM through an AudioWorklet and posts buffered float frames to the main thread.
- New WebSocket endpoint `/api/voice/ws` in the loopback console: first text frame authenticates with WEB_TOKEN (no token in URL or logs), binary frames feed `PcmStream`, and the server emits `ready`, `speech_start`, `partial` and `final` JSON events. Unknown origin is rejected; raw audio is never persisted.
- The console voice loop prefers AudioWorklet + WebSocket PCM streaming when available, and falls back to the existing WAV chunk / MediaRecorder paths on failure. Existing VF-1..VF-4 regression tests still pass.

## SSOT P2 incremental: local latency metrics (2026-12-31)

- `PcmStream` final events now include measured `endpoint_ms`, `stt_ms`, and first `partial` latency in `data`, using an injectable clock for deterministic tests.
- The console keeps the newest 20 local voice samples under `localStorage["aidog_voice_metrics_v1"]` and exposes `window.vfVoiceMetrics()`: final endpoint/partial/STT timings, barge-in interruption delay, and TTS first-audio delay. Samples contain timings only, never audio or transcript text.

## SSOT P2 incremental: echo-cancelled capture constraints (2026-12-31)

- `getUserMedia` now requests `echoCancellation`, `noiseSuppression` and `autoGainControl` true by default, reducing TTS echo and keyboard noise while keeping barge-in path.
- Browser localStorage metric check passed (record/read two samples); `voice_stream` module verified on the real Mac runtime Python 3.12.8 as well as on Linux.

## SSOT P2 verification: live isolated WebSocket test (2026-12-31)

- Started an isolated console instance on port 19999 with a temporary secrets/settings/state directory; WebSocket handshake returned 101, token auth returned `ready` with 16 kHz s16le framing, and PCM sine/silence input produced `speech_start` over the live socket.
- N02 latency thresholds and real-microphone end-to-end still require device acceptance; see internal `docs/acceptance/P2_PROGRESS_2026-12-31.md`.

## SSOT P2 tuning from real Mac SenseVoice stream test (2026-12-31)

- Defaults tuned for N02 server-side targets: `silence_ms=200`, `partial_interval_ms=220`, `min_speech_ms=100`.
- Isolated Mac server with real SenseVoice model (zh.wav streamed as 16 kHz PCM over `/api/voice/ws`, 20 ms frames in real time): 3 runs produced endpoint_ms 294.5 / 278.8 / 284.8, first_partial_ms 347.1 / 367.2 / 340.8, stt_ms ~137-142; transcript stable. (First cold run warms the model and is excluded.)

## SSOT P2 verification: real browser AudioWorklet to WebSocket STT (2026-12-31)

- Playwright Chromium with fake microphone audio (`/tmp/aidog-test-voice.wav`, derived from a local TTS clip) against an isolated live console instance: `vfStart()` opened `/api/voice/session`, loaded `/static/voice-worklet.js`, connected `/api/voice/ws`, and produced a final transcript routed into the voice session.
- Observed final metric: endpoint_ms 71.1, stt_ms 70 ms, partial_to_final_ms 376 ms (first partial on cold model included model load: 2115 ms; warm Mac WS runs measured 341-367 ms). Zero page errors.
- Remaining for N02 acceptance: warm real-microphone run, TTS first-audio <=800ms, barge-in <=150ms, multi-turn/noise/echo checks.

## SSOT P2 verification: TTS first-audio and barge-in path (2026-12-31)

- Real `/api/say` on an isolated server: cold edge-TTS request returned MP3 in ~3.5 s, cached repeat returned in ~15 ms (state cache). Browser `vfPumpTts` metric recorded `first_audio_ms=7` when a local audio route answered immediately; this proves the client playback metric and path, while cold provider TTS remains network-dependent.
- Fake-audio browser run exercised the barge-in path (`event="barge_in"`) with zero page errors; however the harness audio started before TTS, so its `interrupt_ms` value is not a valid N02 interruption measurement. A controlled speech-after-TTS-start test remains required.

## SSOT P2 verification: controlled barge-in timing (2026-12-31)

- Controlled browser run: TTS audio (long local WAV route) started first, fake microphone input began speaking after 1.5 s of silence while TTS was still playing.
- Result: `first_audio_ms=10`, `barge_in.interrupt_ms=0`, audio paused and state returned to listening, zero page errors. This verifies the client interruption path and timing metric under a speech-after-TTS-start scenario (device/hardware acceptance still pending).

## SSOT P2 verification: multi-turn, low-noise rejection and no-audio-persistence (2026-12-31)

- Browser fake-microphone multi-round run (two speech clips separated by 1.5 s silence): 2 final transcripts (`Voice Cha On.`, `Voice channel online.`), 2 user transcript rows; warm second turn `first_partial_ms=242.2`, `endpoint_ms=239.9`; first turn cold STT model load `first_partial_ms=2022.6`. Zero page errors.
- Low-level noise run (3 s random noise amplitude 0.004): 0 `final` events, 0 barge-ins, zero page errors (VAD threshold rejected background noise).
- After both runs the isolated state directory contained 0 `.wav/.pcm/.webm/.mp3/.ogg` files: raw voice audio was not persisted.

## SSOT P2 incremental: transient/cough rejection and thinking barge-in (2026-12-31)

- Server VAD now emits `speech_start` only after `min_speech_ms=80` (short 60 ms loud transient/cough is ignored; no final, no barge-in).
- Console barge-in now also interrupts a `thinking` state (sends `barge_in`, clears thinking/audio and returns phase to listening), so speaking during model thinking cancels the turn before the new transcript.

## SSOT P2 incremental: stop keeps half sentence and continue resumes (2026-12-31)

- Stopping voice capture with a non-empty partial now saves the half sentence to `localStorage["aidog_voice_resume"]`, keeps one visible transcript line (no duplicate), and clears on consumption.
- Restarting and saying a continue phrase (`继续` / `接着写` / `continue`; source uses unicode escapes) sends the preserved half sentence to the new voice session without duplicating the transcript row. Other new speech clears the stale resume text.
- Verified in browser fixture: stop saved `明天上午十点`, one line; `接着写` posted `明天上午十点`, line count stayed 1, resume key cleared.

## Full-duplex lifecycle, echo/noise filtering and stop phrase (2026-12-31)

- Leaving the voice view now stops the microphone unless background listening
  (`#vsBgListen`) is explicitly enabled; the home mic button toggles
  start/stop instead of only navigating. When the mic stays on outside the
  voice page, a fixed Stop pill (`#vsFloatStop`) is always visible.
- Saying a stop phrase (`停止/停/别说了/关闭语音/stop/...`) ends the voice
  session (when no takeover job is active; during a takeover the existing
  voice-command router handles cancel/pause/resume/steer).
- Streaming PCM finals/partials that contain only punctuation or a single
  Latin letter are dropped (`mycore.voice_stream.meaningful_text`), and the
  console suppresses TTS-echo-like fragments while speaking and does not
  barge on raw `speech_start` energy — it waits for partial/final text.
- Server voice turns now emit `sentence` events as model deltas complete a
  sentence (plus a final tail), so TTS starts before the full reply finishes.
  Barge-in settles the pending playback promise immediately (generation
  counter) so a cancelled clip cannot clobber the next reply's audio state.
- Voice turns share the console transcript (`data/mycore_service/sessions/web.jsonl`);
  the Chat view now live-appends voice user/assistant rows when open and
  reloads stale history when entered, so voice exchanges are visible in Chat.
- Voice check playback timeout is 15 s (the test sentence clip is ~4.6 s;
  the old 4 s timeout reported a false playback failure).
- Desktop shell registers the global wake/toggle shortcut
  `CommandOrControl+Shift+Space` (Cmd+Shift+Space on macOS) and forwards
  `shell:toggle-voice` to the console full-duplex session.
