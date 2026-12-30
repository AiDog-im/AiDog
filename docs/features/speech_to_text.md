# Speech to text — the ears (car VOICE-2)

Status: shipped in car VOICE-2 (0.5.181). Module `mycore/stt.py`; contract
`web/server.py` (`/api/stt`, `GET /api/voice`, `settings.media.stt_engine`,
`settings.media.stt_language`); console rows in `web/static/index.html` (the
Media card). Companion pages: [voice_session.md](voice_session.md) (the wake
word and the turn it feeds), [capabilities.md](capabilities.md) (the `media`
block), [voice_announcements.md](voice_announcements.md) (the other direction).

Transcription is still **fully local**: no audio and no text leaves this
machine. What changed is *which* local ears are listening, and whether the
person can tell.

## 1. The complaint this car answers

The owner said the dog "经常转错转歪" — often hears the wrong words. Two causes,
both real:

1. **The default weight was the worst one.** The console offered exactly one
   control, *Speech-to-text model*, with options `tiny / base / small`. The
   server's own default is `auto`. `auto` was not among the options, but the
   row is a `<select>`: showing it a value it has no `<option>` for leaves it on
   the first one — `tiny`. So every open-and-SAVE pinned the smallest whisper
   weight, silently, on a machine that had `small` cached. Measured on this
   machine (edge-tts clips, 2.9–7.2 s): `tiny` heard 语音 as 以音, `base` heard
   报销 as 爆销, both wrote Traditional on Chinese; `small` was right and
   **slow** (RTF ≈ 0.7 — a 5 s clip took ~3.5 s).
2. **Whisper itself is the weak ear for Chinese.** Even `small` needs a prompt
   to stay in Simplified, and short Chinese utterances are where it guesses.

## 2. The engine choice — measured, not assumed

| engine | Chinese punctuation | hears English right | speed | verdict |
|---|---|---|---|---|
| sherpa-onnx **SenseVoice** `zh-en-ja-ko-yue-int8-2024-07-17` | yes | yes ("3 this afternoon") | RTF 0.02–0.03 | **shipped** |
| SenseVoice `…-int8-2025-09-09` (Cantonese build) | no | no ("FREE" for "three") | same | rejected — tags every clip `<\|yue\|>` |
| faster-whisper `tiny` | via prompt only | yes | fast | rejected (mis-hears) |
| faster-whisper `base` | via prompt only | yes | fast | rejected (mis-hears) |
| faster-whisper `small` | via prompt only | yes | RTF ≈ 0.7 | kept as the fallback |

SenseVoice is 163 MB of weights (`model.int8.onnx` + `tokens.txt`), runs on
`sherpa-onnx` with `onnxruntime`, and punctuates Chinese by itself — the
sentence that comes back is a sentence, not a run of characters.

**Whisper keeps a prompt.** `WHISPER_PROMPT` is a 17-character Chinese
sentence asking for Simplified; it flips Traditional to Simplified and fixes
"以音"→"语音" without hurting English. Forcing `language="zh"` was tried and
**rejected**: it corrupts English speech.

## 3. One contract, two engines

```
transcribe(data, *, engine="auto", model="auto", language=None)
  -> {"text", "language", "duration", "engine", "model"}
```

- `engine="auto"` → SenseVoice **if its weights are installed and its module
  imports**, else whisper **if a weight is cached and its module imports**,
  else nothing. `pick_engine()` states that order; it never guesses.
- An **explicit** engine that is missing is an honest failure — the console
  says so, the API answers `503 unavailable` with the install command. There is
  no silent fallback: a person who picked an engine deserves to know it is not
  there rather than to get the other one's mistakes.
- `describe(prefer)` reports the **preference's own** engine. `engine: ""`
  means *the one you picked is absent*, which is a different fact from *nothing
  works* (`installed` says that). It prints no weight path and echoes no
  preference it was not given.
- `clean_text()` drops whisper's own `<|…|>` tags, turns `▁` into a space, and
  **closes the spaces** the model puts between Chinese ideographs while keeping
  the space around Latin words. `looks_chinese()` counts scripts: kana and
  hangul are not Chinese, and a mostly-Latin line is not Chinese.
- Decode goes through `av` (`AudioResampler("s16","mono",16000)`) because
  faster-whisper and sherpa want the same 16 kHz mono float32 buffer.

## 4. The install road — printed, never walked by the console

The console is a **reader**. It says:

```
python3 -m mycore.stt install
```

and does not download anything itself. The CLI:

- resolves the published archive, downloads it, and **verifies the byte size**
  against the published figure (within 1%);
- unpacks by basename into the profile's `stt/<name>/`, renames from a temp
  sibling, and treats a half-written weight as **not installed** — a folder that
  looks ready but is not is worse than no folder;
- is idempotent (`install` on an installed model is a no-op; `--force`
  re-downloads), and `status` prints what is present without touching the
  network.

`AIDOG_STT_DIR` overrides the location (used by the tests).

## 5. The console — three rows, four honest sentences

The Media card now carries **three** rows, and the third fact the old one
control conflated is gone:

| row | setting | options |
|---|---|---|
| **Ears** | `media.stt_engine` | `auto` · `sensevoice` · `whisper` |
| **Whisper model** | `media.stt_model` | `auto` · `tiny` · `base` · `small` |
| **Spoken language** | `media.stt_language` | `auto` · `zh` · `en` · `ja` · `ko` · `yue` |

`auto` is representable in every row now, which is the whole bug in §1. Every
option label comes from the pack (`media.stt.engine.*`, `media.stt.model.*`,
`media.stt.lang.*`), never from the wire value.

`sttCapHint()` writes one of four sentences under them:

1. nothing installed → red, names the road (`python3 -m mycore.stt install`);
2. the picked engine is absent → red, says which one and how to get it;
3. whisper is the ear in use → names the **weight** doing the work and the
   install command (so the answer to "why does it hear badly" is on screen);
4. SenseVoice is listening → says so, and that it needs no cloud.

The `/api/voice` answer carries the facts behind those sentences:
`available`, `engine`, `preferred`, `model`, `installed`, `command`.

## 6. The ears' own verdict (car VOICE-3)

The owner's older complaint was "it hears the wrong words". The worse case is
quieter: **it hears the wrong words and does not say so** — the person acts on
a sentence nobody said. `judge()` answers that from facts the call already has
(audio length, the words that came back, which engine answered). No second
model call, no network, and the verdict never carries a copy of the text.

| signal | rule | what it means |
|---|---|---|
| `empty` | no units at all | the clip held no words (room noise) |
| `thin` | < 0.4 units/s (clips ≥ 1 s) | something was said, but not a sentence |
| `fast` | > 12 units/s | the ear filled a silence |
| `short` | ≤ 2 units from ≥ 2.5 s | a long clip with two words in it |
| `canned` | exact match on `HALLUCINATIONS` | the canned line these models say to silence |
| `repeat` | same squashed text as the last clip, ≥ 4 units | a loop, not a repeat (one-word repeats are people) |
| `weak` | whisper `tiny`/`base` answered | the weights measured to mis-hear short Chinese |

`units()` is script-neutral on purpose: one ideograph and one Latin word are
each one unit, so a single rate threshold means the same thing in both
languages. `verdict` is one of `ok` / `doubtful` / `empty` and `flags` names
every signal — a flag list is evidence, a verdict is only the summary.

**One thing is dropped, not shown**: `noise` (a `canned` answer). Sending
"Thank you for watching" as a command is the defect this car exists to stop.
Everything else is shown and still used — the person can see what was heard
and correct it, and a doubtful-but-real command must not vanish.

The server keeps **one string in memory** (the previous clean transcript) so a
loop can be told from a repeat. It is never written to disk, never logged, and
never returned: the verdict block carries counts and class names only.

The console draws it as ONE line under the card's live transcript
(`#vsDoubt`, `role="status" aria-live="polite"`), most useful fact first —
what happened, then why, then what to do — and clears it on the next clean clip
(a warning that cannot go away teaches people to ignore warnings). The window
reads the same block and answers with its own toast; both surfaces drop only
the canned case.

## 7. The door the sentence points at (car VOICE-4)

VOICE-2 named the engine to install; VOICE-3 said when the ear doubted itself.
Both sentences ended in `python3 -m mycore.stt install` — a command a beginner
has no idea what to do with. The Media card now carries a small box under that
sentence, **only when there is something to install**:

- the command, selectable in one click (`#sttCmd`, `user-select: all`),
- **"Copy the command"** (`#sttCopy`) — the console is a reader and stays one:
  it copies, it never runs and never downloads (SI-5 asserts the click writes
  nothing to the server),
- the size, **before** the click: `install_mb` (whole megabytes derived from the
  byte count the downloader verifies — 163 MB), wrapped in the pack's own
  sentence. A build that cannot measure it says so rather than print `0 MB`,
- and one sentence about what happened: copied, or "select it yourself" when the
  page has no clipboard (plain http, headless) — verbatim one of two true
  sentences, never a silent nothing.

It closes again the moment the ear is installed: a permanent button under a
working microphone is noise, and noise is how buttons stop being read.

## 8. Gates

- **core** `python3 -m mycore.tests.run` → `test_stt`: the cleaner, the script
  check, the resolution order, `describe()`'s shape and its refusal to echo a
  preference it was not given, decode per weight size, the installer against a
  **synthetic `file://` archive**, and (VOICE-3) every quality signal with the
  number that produces it — including the two "people are not loops" cases
  (a one-word deliberate repeat is not `repeat`, and a sentence that merely
  contains the word "subtitles" is not `canned`).
- **smoke** `python3 tests/web_console_p3.py` → **1238/1238**: both ear
  settings ship `auto` and survive a whole-block save; `/api/voice` names
  preferred/engine/command; every engine and language is accepted and answered
  for that preference; four invalid values are refused with their own field
  named; a transcription answer names its engine and model **and carries the
  verdict block** whose `units` equals a recount of the text it came with.
- **frontend** `python3 tests/frontend_touch4.py` → **1397/1397**
  (`test_stt_ears` SE-1…SE-13 for the three rows, `test_stt_doubt`
  SD-1…SD-17 for the verdict): a clean clip draws no line, a canned one is
  named in red and never becomes a command, the empty/thin/fast/short/repeat
  sentences carry the server's own numbers, the weak-weight hint names the
  weight and prints the install command without being red, the next clean clip
  clears it, doubtful text still advances the command, the line is a polite
  status region, a Chinese console says it in Chinese, two facts share one
  line without losing either, and the window drops a canned answer and still
  answers a thin one.

Live check on this machine: `AIDOG_STT_DIR=/tmp/sttdir python3 -m mycore.stt
install --url file:///tmp/sttprobe/sv24.tar.bz2` → installed 163.0 MB;
`transcribe` on four clips → correct text in 0.09–0.15 s after a 1.16 s first
load. On a host with only whisper cached, `describe()["engine"] == "whisper"`
and the console says which weight is listening.


## 9. Portable voice runtime, mirror fallback and one-click install (0.5.190+)

A portable folder starts an isolated interpreter, so the voice engines and
decoder now travel inside `runtime/`:

- `deploy/portable/voice_runtime.py` is the reproducible dependency step.
  It installs pinned architecture wheels for `edge-tts`, `sherpa-onnx`,
  `numpy` and `av` (PyAV) into the runtime's own site-packages for
  `linux-x64`, `macos-arm64`, `macos-x64` and `windows-x64`.
- `deploy/portable/build.py --voice --runtime <dir>` runs that step while
  assembling a folder; `mycore/__init__.py` adds the bundled site-packages
  path before submodule imports, including Windows' `Lib/site-packages`.
- `mycore.stt.install()` still downloads the official SenseVoice archive
  first. When GitHub's release-assets host is blocked, it falls back to the
  same model files from `hf-mirror.com` (tokens first, then the ONNX weight);
  a failed mirror is removed and leaves any prior model untouched.
- The console's Media card offers a one-click **Download voice pack** button
  backed by `POST /api/stt/install` (Bearer-gated, detached child, progress
  from state JSON). The old copy-command door remains for operators who
  prefer a terminal.
- `mycore/tts.py` uses the bundled `edge_tts` module when no PATH binary
  exists; on macOS the console falls back to the built-in `say` command and
  returns WAV (`audio/wav`) when the online engine is unavailable.


## 10. Voice check card (SSOT Phase A, 2026-12-29)

The Media card now opens with a one-tap **Voice check** card (E-VOICE-2): it
answers "can I talk to AiDog right now?" in one click with four honest rows
instead of asking a beginner to interpret five separate settings.

- **Microphone** — a real `getUserMedia({audio:true})` request followed by
  stopping the track; permission refusal and "no microphone found" are named
  separately, with the fix (browser/system privacy setting) in the text.
- **Speech recognition** — the live `/api/capabilities` media.stt read
  (`available` and a resolved `engine`), so a missing voice pack fails the row
  and points at the download card below instead of faking a pass.
- **Speech synthesis** — a real `POST /api/say` round-trip for one short
  localized test line using the same path as chat replies (edge/local/byok
  rules unchanged; failure shows a plain-language reason, no secret/path).
- **Playback** — the returned audio is played through an `Audio` element and
  only counts as ready when playback actually starts/ends; a blocked output
  device is reported as its own row failure.

The summary line is "Voice is ready: you can talk to AiDog." only when all
four rows pass; otherwise it says some checks need attention and the failing
row carries the next action. Nothing is saved to settings and no microphone is
opened until the button is pressed.

Regression: `tests/frontend_touch4.py` `test_voice_check_card` (VC-1…VC-5)
covers the four row names, the all-green path with a stubbed WAV/Audio,
missing STT pack, denied microphone permission, and the Chinese pack/zero page
errors. Locale keys `vc.*` (18 keys, en/zh parity) bring packs to 4002.
