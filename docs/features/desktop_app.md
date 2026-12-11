# AiDog Desktop (car HUB-2, 0.5.162)

**The problem this ends:** the product had two surfaces and neither was a
window to *talk* in. The console is an instrument panel — eleven views, built
for the owner who wants to see everything — and the HUD is a 460×64 strip for
glancing. So the everyday act ("say something, get an answer") happened in a
browser tab, next to a settings page it does not need.

AiDog Desktop is a third surface, deliberately **not** a copy of the console:

| | console | AiDog Desktop |
|---|---|---|
| job | see and change everything | talk, and see what is happening now |
| views | 11 | one conversation + four layouts |
| writes | every setting | the layout, the model, pause/resume |
| exit | — | one link: 「控制台 →」 |

The console keeps every view it had. The desktop window never re-renders one of
them: a duplicated settings page would drift from the real one within a
release, so its status strip is **read-only** and the single console link is
the only door.

## Naming (adjudicated, 2026-12-11)

`AiDog HUB` was the working name in the design car. It is **`AiDog Desktop`**
on every surface the owner sees: window title, brand, tray tooltip, installer
product name. Reason: the window is a place on the desktop, not a hub of
other things — nothing routes *through* it, and after the four layouts landed
it no longer reads as "the one big screen". The package id stays
`aidog-desktop` (already shipped, and renaming an install path breaks every
existing install for a word).

## Four layouts, one window

`settings.json` → `desktop.mode`, one word from a closed set. **`presence` is
the shipped default**: the owner's ruling is that the quiet voice-first face
is what the tray companion opens, and the denser layouts are a choice, not a
default.

| mode | what is on screen | who it is for |
|---|---|---|
| `presence` | a breathing orb, the last answer, one input | voice conversations; the everyday face |
| `cockpit` | status chips, today on the left, this turn on the right | a working session with the console's questions answered |
| `deck` | one column, keyboard first (⌘K) | long typed conversations |
| `studio` | session cards (terminal + turns), wider inspector | returning to yesterday's work |

The layouts are CSS on the same DOM (`html[data-mode]`); no layout owns a
second copy of the transcript, and switching is instant. An unknown word is
refused by the settings grammar (`desktop.mode must be one of: ...`) rather
than silently ignored, so a hand-edited file cannot leave the window faceless.

## One decision, made on the server

The window must answer a spoken turn in kind. It does **not** read the reply
matrix itself — that would be a second copy of a rule that already exists:

```
POST /api/chat  {text, surface: "desktop", input: "typed" | "voice"}
  -> event: done  {text, stop, ..., speak: true, speak_lang: "zh"}
```

`speak` is computed by the same `conversation.reply_modality(cfg, "desktop",
kind, chars=len(receipt))` every other delivery path calls, so the desktop
channel is a **fourth channel** in `mycore.conversation.CHANNELS`
(`console`, `tg`, `desktop`) and appears in the console's conversation card
like the other two. A reply longer than `max_voice_chars` stays text — never
truncated to fit.

`surface` and `input` are optional: an absent field leaves every existing
client byte-identical, and an unknown word is a 400 naming the field.

## Served from the same origin

`GET /app` serves `desktop/app/index.html`; `/app/<file>` serves the rest of
that directory with a containment check (`is_relative_to`) and the console's
MIME map. Same loopback origin as the console, therefore:

- the browser token in `localStorage` is the one the console uses;
- `/static/i18n/<lang>.json` (the locale packs) is shared;
- every `/api/*` route is shared — no shadow API, no second auth path.

The window is self-contained: inline CSS/JS only, no external script, style,
font or image, and it opens offline. The one sprite is inline SVG.

## What it deliberately does not do

- **No duplicated console views.** No settings page, no skills, no pipeline,
  no exchange, no community. Read-only status + one console link.
- **No shadow writes.** It writes `desktop.mode`, `mycore.model`, and
  pause/resume — through the same `/api/settings` and `/api/control` the
  console uses.
- **No stealing focus.** A tool result appends one line to the transcript and
  updates the inspector; it never opens a panel, changes the layout, or moves
  the caret.
- **No live region on the transcript.** A streamed answer mutates once per
  token; announcing it would read the answer as confetti. One sr-only
  sentence per finished turn instead.

## Gates added

- **core `+3`** — the desktop channel ships in the matrix (`typed` stays
  `text`, `voice` answers `voice`), a stored desktop block is parsed like any
  other channel, and the 3×2×3 round-trip table now covers it.
- **console smoke `+17`** — `desktop.mode` default/round-trip/three refusals,
  the desktop cell in the conversation grammar, `/app` served as html,
  `/app/app.js` as javascript, `/app` refusal to escape its directory,
  `/app` 404, and the chat surface: desktop+voice says `speak`,
  desktop+typed does not, a console turn carries no `speak` key at all, and
  `surface`/`input` refusals name their field.
- **console UI `+3`** — the desktop row shows the shipped default when the
  block is absent, a desktop change travels in the whole-block write with its
  siblings, and the shell's own `version` is pinned to `VERSION` (it had
  drifted 88 releases behind while no gate read that file).
- **portable `+7`** — a folder carries `desktop/app`, and the gate asks that
  folder's **own** console for `/app` (html), `/app/app.js` (javascript),
  proves `/app/../web/server.py` is a 404, and proves the Electron shell
  around the window is absent.
- **desktop `23/23`** — the Electron shell's own legs (repo/supervisor), with
  the main window repointed at `/app`.

## Packaged builds

| artifact | how it is made | what it is |
|---|---|---|
| `aidog-desktop-<ver>-win-x64.exe` | `npx electron-builder --win portable --x64` | the window as one portable file (no install, no admin) |
| `aidog-desktop-<ver>-mac-x64.zip` · `-mac-arm64.zip` | `npx electron-builder --mac dir --x64 --arm64`, then `tmp/zip_app.py` | the window as `AiDog Desktop.app`, both architectures |
| `aidog-portable-<os>.zip` | `deploy/portable/build.py --runtime <dir>` | the **console** with its own interpreter |

The first two are the window, not the console, and they say so:

- **Windows is attach-only by design** (`supervisor.js`, decision from car J):
  there is no `python3`/`tmux` on a bare Windows box to spawn, so a spawn that
  cannot exist is refused up front with one sentence naming the real options —
  start the console (portable `Start AiDog.cmd`, or `bash
  deploy/boot_services.sh` under WSL2) and reopen, or point `AIDOG_WEB_PORT` at
  a console already running.
- **macOS** attaches the same way, or spawns `python3 server.py` from the AiDog
  folder it can identify (`AIDOG_REPO`, a dev-relative dir, or a checkout it sits
  inside). It carries no interpreter.
- The console that needs no Python at all is `aidog-portable-<os>.zip`.

Both `.exe` and `.app` are **unsigned**. A build machine cannot sign what it has
no certificate for, so the expectations are written down instead of discovered:
SmartScreen warns once, and Gatekeeper refuses an unnotarised app until it is
opened with a right-click (or the quarantine bit is cleared).
`CSC_IDENTITY_AUTO_DISCOVERY=false` stops electron-builder hunting for a keychain
that does not exist, and `--mac` on Linux produces `.app` + zip but never a
`.dmg` (that target needs macOS).

The mac zips are written by `tmp/zip_app.py` with `ditto` semantics because
electron-builder's 7za target follows the Electron Framework's version symlinks:
one 223 MB binary stored three times, 367 MB where the app is 130 MB.

The shell is only a window: it loads `http://127.0.0.1:<port>/app` from the
console it attaches to, so the packaged binary and a browser tab render the same
files from the same origin.
