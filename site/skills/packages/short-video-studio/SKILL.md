---
name: short-video-studio
description: Use when the user explicitly asks to turn a topic or script into a finished short video locally (9:16/16:9/1:1, narration, subtitles, background music) using a user-approved local MoneyPrinterTurbo installation. Not for uploading/publishing to social platforms, not for automatic paid generation, and not for promising copyright-free assets or income.
metadata:
  version: 1.0.0
  author: aidog
compatibility: Optional local tool; needs user-approved Python 3.11+/uv and a local MoneyPrinterTurbo installation; credentials come only from AiDog credential slots.
---

# short-video-studio — local short videos with MoneyPrinterTurbo

Turn one topic (or a batch of topics) into a finished local MP4 with
MoneyPrinterTurbo: script, Pexels stock footage, Edge TTS voice-over,
subtitles and background music. This skill is a **safe wrapper**: it never
installs, calls paid APIs or generates video without the user's approval.

## When to use / when NOT to use

Use when the user explicitly wants:
- a local short video from a topic/idea/script;
- 9:16 portrait, 16:9 landscape or 1:1 square output;
- Chinese/English narration, subtitles and background music;
- a batch of several topics, repeated generation in a template style;
- MoneyPrinterTurbo installed/configured or a failed generation diagnosed.

Do NOT use for:
- automatic uploading/posting to TikTok, Douyin, YouTube, Instagram, etc.;
- making money claims, guaranteed viral growth, or "copyright-free" promises;
- automatically spending on paid video/LLM/TTS providers without confirmation;
- silently installing software, downloading arbitrary scripts, or pasting API
  keys into chat.

## Beginner workflow (follow in order)

### 1. Ask only what is needed
Ask the user for the topic (or paste the script), and use defaults unless they
say otherwise:
- aspect: `9:16` portrait (or `16:9`, `1:1`; templates: `knowledge`, `promo`,
  `landscape`, `square`);
- language/voice: Chinese `zh-CN-XiaoxiaoNeural` (or `no-voice`);
- number of videos: 1 (batch = multiple `--subject` values or `--subjects-file`).

Do not ask for API keys in chat. If keys are missing, point to the console:
**Settings → Credentials → MEDIA** rows `PEXELS_API_KEY` and `MPT_LLM_API_KEY`.
- Pexels free API key: https://www.pexels.com/api/ (stock footage; free quota).
- LLM key: the provider the user chooses (OpenAI-compatible, DeepSeek, Kimi,
  Gemini, etc.); mention that LLM usage may cost money on their provider.

### 2. Resolve paths and run the read-only check
`SKILL_DIR` is the directory containing this `SKILL.md`.
Run from the AiDog install folder (the folder containing
`deploy/aidog_secrets.py`):

```bash
python3 "$SKILL_DIR/scripts/mpt_runner.py" --check --provider <provider>
```

This checks Python 3.11+, `uv`, MoneyPrinterTurbo and the credential slots;
it does not use the network or generate anything. It prints `AIDOG_MPT_READY`
or `AIDOG_MPT_NEEDS ...`.

### 3. Install (only after explicit user approval)
If the check says install/uv is needed:
1. Show the user what will happen: download official MIT MoneyPrinterTurbo
   `v1.3.13` into `~/MoneyPrinterTurbo`, use `uv` to install its Python
   dependencies, then generate locally. Ask explicitly: "Allow installing the
   video tool and its dependencies?" Only continue after yes.
2. If `uv` is missing, show the official installer command and ask approval
   (do not run `curl | sh` / `irm | iex` without permission):
   macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   Windows PowerShell: `irm https://astral.sh/uv/install.ps1 | iex`
3. After approval run:
```bash
python3 "$SKILL_DIR/scripts/mpt_runner.py" --install --check --provider <provider>
```
Never copy credentials into chat, argv, or `config.toml` yourself.

### 4. Preview the plan (no spend)
```bash
python3 "$SKILL_DIR/scripts/mpt_runner.py" --dry-run \
  --subject "<topic>" --aspect 9:16 --provider <provider>
```
Show the user: topic count, aspect, voice, provider/model, output folder, and
that stock footage/Edge TTS are free while the LLM provider may charge.
Ask for one explicit confirmation before generation or a batch (list the
batch count and any possible paid provider).

### 5. Generate with credentials injected by AiDog
Run with the two slots injected in the child environment (never printed):

```bash
python3 deploy/aidog_secrets.py shell-env PEXELS_API_KEY MPT_LLM_API_KEY --exec \
  python3 "$SKILL_DIR/scripts/mpt_runner.py" --confirm-spend \
  --subject "<topic>" --aspect 9:16 --voice zh-CN-XiaoxiaoNeural \
  --provider <provider> [--model <model>] [--base-url <url>]
```

For multiple videos, repeat `--subject` or pass `--subjects-file <file.txt>`.
The runner prints `AIDOG_VIDEO_READY path=... bytes=... aspect=...`; copy the
final MP4s into `~/AiDogVideos` (or `--out-dir`) and report those absolute
paths and a short summary to the user. If a run fails, quote the short
`MPT_SUBJECT_ERROR` (credentials are redacted) and the log path from the
upstream `MPT_RESULT`/tail.

Templates: add `--template knowledge|promo|landscape|square` to pick default
aspect/voice; `--no-voice` makes a silent video; `--script "<script>"` uses a
prepared script instead of letting the model write one.

## Approval points (hard gates)

- **Install/network**: downloading MoneyPrinterTurbo or uv, or installing
  dependencies, requires explicit user approval; default is no.
- **Spending**: real generation requires `--confirm-spend`; paid video/TTS
  providers and batch jobs need explicit cost/count confirmation. Never use
  undocumented paid flags.
- **Publishing**: do not upload/publish automatically. After generation, tell
  the user to review footage licenses, captions, platform AI labels and
  upload manually. See `references/publishing-checklist.md`.
- **Files**: never overwrite existing videos or config; output uses a fresh
  timestamped filename. The runner backs up and restores `config.toml` so
  API keys are not left written by this wrapper.

## Honesty / limits

- MoneyPrinterTurbo is a third-party MIT project; software is free but LLM/API
  providers may charge and free tiers have limits.
- Pexels/Pixabay/Coverr material is stock under their own licenses, not
  "copyright-free"; AI-generated content also follows provider/platform terms.
- The skill does not promise views, virality or income; it never claims a
  video is finished without an existing non-empty MP4 file.
- If credentials are missing or rejected, name the slot (not the value) and
  report the provider error class; never print secrets.
