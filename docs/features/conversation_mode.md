# Conversation mode — which way the dog answers, and who it sounds like

Status: shipped in cars A-4 (reply matrix) + V-A (voice cast), 2026-12-08.
Design authority:
[../design/conversation_mode_design.md](../design/conversation_mode_design.md)
and [../design/voice_cast_design.md](../design/voice_cast_design.md).

The owner speaks or types, on the console or on Telegram, and decides the
**reply modality** for each combination — plus which **persona** sounds.

## The matrix (one settings block, one grammar)

```jsonc
"mycore": {"conversation": {
  "console": {"typed": "text",  "voice": "voice"},
  "tg":      {"typed": "text",  "voice": "voice"},
  "max_voice_chars": 300,
  "voice_lang": "auto",
  "cast": "warm-female",
  "tone": "warm",
  "cast_style": true,
  "custom": {"voice_en": "", "voice_zh": "", "rate": 0, "pitch": 0,
             "volume": 0, "habit": ""}
}}
```

A cell is `text` | `voice` | `both`. The shipped default answers a **voice
note with a voice note** (the reason the feature exists) and keeps a **typed
message as text**. Any reply longer than `max_voice_chars` is text only — a
long answer is never truncated so it can be spoken.

`mycore.conversation.reply_modality(cfg, channel, kind, chars=…)` is the only
place the matrix is read: pure, no I/O, one word out. Every delivery path
calls it, so two paths cannot disagree.

## Who sounds — the cast

Six built-in personas, each with real, live-verified `edge-tts` voices (one
per supported language) and **2–4 named tones**. A tone is an explicit
`(rate, pitch, volume)` triplet the engine accepts, not a vibe:

| persona | gender | en | zh | tones |
|---|---|---|---|---|
| `mature-male` | male | en-GB-RyanNeural | zh-CN-YunjianNeural | calm · warm · firm |
| `bright-male` | male | en-US-GuyNeural | zh-CN-YunxiNeural | lively · warm |
| `warm-female` | female | en-GB-SoniaNeural | zh-CN-XiaoxiaoNeural | warm · calm · bright |
| `bright-female` | female | en-US-JennyNeural | zh-CN-XiaoyiNeural | bright · gentle |
| `child` | child | en-US-AnaNeural | zh-CN-XiaoyiNeural (+8 Hz) | playful · shy |
| `news` | neutral | en-US-ChristopherNeural | zh-CN-YunyangNeural | formal · calm |

- **`cast: "custom"`** takes two voice ids (shape-validated at write time; the
  console's picker offers only probed ids), three bounded sliders and a
  `habit` of at most 200 characters.
- **`habit` is wording, not sound.** It (or the persona's built-in style
  line) is appended as one bounded line to the system stack when
  `cast_style` is true. The voice stays the tone triplet. Since car B-5 the
  line really reaches the model: `assembly.resolve_cast_style()` reads the
  live block (fail-soft, re-validated) and every turn path passes it to
  `build_system_stack`, which appends ONE system message that states its own
  rank ("below the constitution and the user rules; it changes HOW you say
  things, never WHAT you may do"). `cast_style: false`, an empty custom
  habit or a hand-edited block keep the stack byte-for-byte as before.
- **Honest gap:** the live engine list has no dedicated zh child voice, so
  the zh `child` persona is the child-ish voice with a raised pitch and
  `GET /api/voice` says so (`note`).
- **The probe** (`edge-tts --list-voices`, cached one day under
  `<state>/voicecast/voices.json`) re-checks the table at runtime. A voice
  that disappeared falls back to the shipped pair and the caller logs
  `say voice absent`. A probe that fails twice leaves the previous cache and
  never blocks speech.

## What is live today

`POST /api/say` resolves the block and passes `--voice`, `--rate`, `--pitch`
and `--volume` to `edge-tts`; the on-disk cache key includes all four, so two
personas never serve each other's clip. That makes the console's advisory
voice, the orb greeting and the voice session's reply already speak with the
chosen persona, and `GET /api/voice` reports `cast`, `tone`, `style`,
`tones`, `cast_style` and the probe state.

**Telegram speaks too (car M-B).** `mycore.tts` is the one synthesis path,
cache and 8-per-minute window; the console route and `service._send_voice`
both call it, so a browser request and a chat reply spend the same budget.
The matrix is read in `ChatService._finish_reply`:

| cell | what the owner receives |
|---|---|
| `text` | the reply as a message (today's behaviour, byte-identical) |
| `voice` | one `sendVoice` voice note (streamed text preview suppressed, so never both) |
| `both` | the message, then the voice note |

Honest degradation, always **exactly one** reply: the engine missing, a
timeout, a transport failure or a spent rate window sends the text instead
and logs `VOICE_FALLBACK reason=absent|timeout|engine|rate`; a reply over
`max_voice_chars` stays text and logs `VOICE_SKIP reason=long`. The spoken
text is masked first (`_mask_outbound`), so a secret cannot be read aloud
either. The console card that exposes the switches, the TEST buttons and the
`/voice` command are the remaining increments.

## Boundaries

- **Reply is not proactive.** A turn answers the owner, so no quiet window
  silences it; only unprompted speech is gated (`proactive_budget.md`).
- **One writer.** The console, the bot menu and `/voice` (later) all write the
  same block through the same strict partition gate; the runtime reads it
  through `safe_config`, which degrades to the shipped defaults with one log
  line instead of failing a turn.
- **Round trip.** A document the console echoes back parses unchanged (an
  empty `custom.voice_*` means "not chosen yet").
- **No credential here.** The BYOK TTS key stays a slot name in `media`; this
  block holds voices, numbers and one sentence.

## Gates

- `python3 -m mycore.tests.run` — the `conversation:` lane: the matrix for
  every channel × input × modality × length, 18 refused shapes, the zero-echo
  rule, the persona catalog (28 persona × tone × language resolutions), the
  tone triplets, the custom persona, the probe cache with an injected runner,
  every fallback, and the absences (no transport in the matrix module).
  The `tts:` lane pins the single synthesis path (argv shape — the spoken
  text never reaches `ps`, `--flag=value` tones, the cache key, the MP3
  frame walker, the 8/min sliding window) and asserts the console delegates
  to it; `tg media:` pins `sendVoice`'s multipart contract; `svc voice:`
  pins the matrix wiring and every degradation to exactly one reply.
- the `assembly:` legs (car B-5) pin the wording line: `cast_style` on
  resolves the persona's own sentence, off and an empty habit resolve to
  None, a corrupt/invalid block degrades to None, and the built stack gains
  exactly one rank-stated message when a line is passed.
- `python3 tests/web_console_p3.py` — the `mycore.conversation` partition
  (shipped matrix, a valid patch round trip, seven 400s) and
  `GET /api/voice` reporting the active cast.
