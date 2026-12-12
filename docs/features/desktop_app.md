# AiDog Desktop (car HUB-2->HUB-8c, 0.5.162->0.5.169)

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

## Tool frames: shapes, never content (car HUB-4, 0.5.164)

The mockups drew tool cards with a duration, a size and a diff. The server sent
`{name, ok}` — so the first port could only print a status word, which is the
"reduced reading" the design car rejected. The contract now carries the shapes:

```
event: tool  {name, ok: null,  path?}                    # the call
event: tool  {name, ok: true|false, ms, chars, lines, path?}   # its result
```

- `ms` is measured around `registry.dispatch` (`time.monotonic`), so it is the
  tool's own time, not the turn's.
- `chars` / `lines` are the result's length and line count — the card can say
  how much came back without ever holding what came back.
- `path` is a **repo-relative POSIX path**, produced by `_tool_path_hint()`:
  only when `args["path"]` is a string, non-empty, ≤512 bytes, free of NUL and
  of `://`, and resolves inside the repository. Anything else is `""` — the
  event is *dropped*, not sanitised.
- **No tool argument and no result text ever reaches the browser.** A tool's
  answer can hold a secret, a machine path or a customer record; a window
  renders a card, so a card is all it gets. The event's key set is closed and
  a gate asserts it.

Each layout draws what the mockup drew, from those numbers:

| layout | what it shows |
|---|---|
| `cockpit` | one row per call: name, path, `42ms · done`, and the size when the card is opened |
| `deck` | one quiet row per call: name, path, `42ms`, verdict (failure in red) |
| `studio` | the card, its duration and verdict, plus a file list and one artifact chip naming the file this turn produced |
| `presence` | nothing — the quiet face is one line and one input, by design |

**Two states the window refuses to fake** — proving the cards in a browser
found both:

- a boot-time `GET /api/chat/history` that lands *after* a turn finished must
  not overwrite the rows that turn wrote (`state.turnGen` guards the read), or
  a fast first message disappears from the transcript;
- a frame with no `ms` is **silence**, not `0ms` (`Number(null)` is `0`, which
  would have printed a measurement nobody measured). An older frame — the
  `{name, ok}` shape 0.5.163 shipped — therefore draws a verdict and no
  duration, and the gate asserts exactly that, so a mixed install shows a card
  rather than a blank.

**What stays design-only, and why** — the mockups also drew marks no tool
reports: added/removed line counts (`+12 −9`), a palette caret, a diff preview
of the previous turn. Those are rendered only when the numbers exist (never as
a zero dressed up as a measurement), and the parity audit lists them by name.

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
- **desktop `37/37`** — the Electron shell's own legs (repo/supervisor/install), with
  the main window repointed at `/app`.
- **core `+7`** — the tool frame's key set is closed (`name`, `ok`, `ms`,
  `chars`, `lines`), the duration is the dispatch's own and non-negative, the
  size and line count match the result text, the log row carries the same three
  numbers, and a **failed** tool still reports its size (a card that says
  "failed" and nothing else is a blank).
- **console smoke `+10`** — `_tool_path_hint()` is the whole privacy promise,
  so every escape is a leg: relative and absolute paths inside the repo become
  repo-relative, `..`-escapes, absolute paths outside, URLs, NUL bytes,
  over-long values, the repo root itself, a non-string `path` and a non-dict
  args all yield `""`.
- **console UI `+23`** — `test_tool_frames` serves the shipped `/app` files
  (not a fixture) and drives one real turn through the stream handler: one
  row per call, the tool's own duration, the path, the size kept inside a
  closed card, the operator opening it, a failure that is not a zero, deck's
  quiet row and its three ask-card ids, studio's card + separator + file list
  + chip that switches the canvas, the run bar naming the open turn, an
  OLDER `{name, ok}` frame that still draws a verdict and no invented
  duration, and the zh pack saying all of it with the same numbers.
- **desktop `+14`** (car HUB-5) — the bundled console, decided in pure Node
  with fakes: no `resourcesPath`/`userData` means no plan; a dev tree and a
  `console/` folder missing its runtime or its `server.py` are half a console
  and resolve to `null`; a first run copies into `<userData>/console`; the same
  `VERSION` already installed copies nothing; a new `VERSION` copies again; an
  installed folder that lost its runtime is reinstalled; the copy filter refuses
  every `DATA_KEEP` path (and everything under it) while letting `VERSION`,
  `web/server.py`, `runtime/python.exe`, `launch.py` and `desktop/app/app.js`
  through; the spawn is `<userData>/console/runtime/python.exe server.py` with
  `cwd` in its `web/`, `PYTHONUTF8=1` and `PYTHONHOME` removed; a healthy
  listener wins over the bundled copy (no copy, no spawn); a build without a
  console keeps the attach-only sentence; a bundled console that never becomes
  healthy is killed; and the **packaging contract** — `package.json` carries an
  `extraResources` entry landing at `to: "console"`, the staged folder is
  gitignored, and the supervisor agrees on the folder name.

## Voice mode: the sphere is the door (car HUB-7, 0.5.167)

The middle of the presence layout is a sphere, and it is a **button**. Clicking
it starts a voice conversation — the one gesture the owner asked for in the
design car, now wired instead of drawn:

| state | what the window says | what it does |
|---|---|---|
| idle | 「在。没在忙。」 | text only |
| listening | 「在听…」 + ripples | records, then posts the audio to `/api/stt` |
| thinking | 「在按你说的做。」 | the same `/api/chat` turn as typing |
| speaking | the answer is played | microphone stays shut until the voice ends |
| back to listening | — | reopened only while voice mode is still on |

**The words can be hidden without leaving the conversation.** 「只听声音」 puts
`#dLast` behind the same clip-rect trick the console's `.sr-only` uses: out of
sight, still in the DOM, still read by a screen reader, still in the transcript
and in the console's Conversations view. The choice is a *display* fact, so it
lives in `localStorage` (`aidog_voice_text`) — never in `settings.json`, never
in a settings write. Esc, a second click, or a refused microphone ends the mode;
a bare click never starts recording on a build that cannot transcribe (HUB-6).

A finished reply that nobody is looking at raises **one** desktop notification:
the shell drops it when the window has focus, and the body is the answer itself
(never a tool argument). Clicking the notification brings the window back.

## The docked companion (car HUB-7)

The HUD (`/app/hud.html`, 460×64, always-on-top, skip-taskbar) now docks to the
**bottom-right** of the working area instead of the top-right — the corner where
Windows users keep trays, notifications and docks. "Fold into HUD" moves the
conversation there; the window keeps running, and a reply while it is docked is
exactly the case the notification exists for.

## Packaged builds — the window is a client

Owner ruling, 2026-12-11: **AiDog Desktop is a client.** One brain per machine,
installed once, updated in one place. The window carries a face, not a copy of
the product — the HUB-5 experiment (a Windows installer carrying a whole
console) was withdrawn in the same week, because two consoles drift and the one
inside an installer is the one nobody ever updates.

| artifact | what it is | what it needs |
|---|---|---|
| `aidog-desktop-<ver>-win-x64.exe` | the window, one portable file (no install, no admin) | a local AiDog install |
| `aidog-desktop-<ver>-mac-{x64,arm64}.zip` | the same window as `AiDog Desktop.app` | a local AiDog install |
| `aidog-portable-<os>.zip` | **the product**: console + its own interpreter | nothing |

`npm run pack:win:portable` refuses to pack when the client rule is broken
(`scripts/require-client-only.mjs`): a `build.win.extraResources` entry, a stray
`desktop/console-win/` folder, or `build.files` missing `install.js` /
`setup.html` all exit 1. `electron-builder` happily ships whatever a leftover
`extraResources` entry names — a 113 MB installer is not obviously wrong until
you look inside it.

### Finding the brain

`desktop/install.js` answers one question in a fixed order, so an explicit word
always beats a guess:

1. `AIDOG_REPO` / `AIDOG_HOME`
2. the folder this window used last time (`<userData>/install.json`)
3. a folder beside the executable (`AiDog/`, `console/`, `aidog-*` children)
4. `%LOCALAPPDATA%\AiDog`, `~/AiDog`, `~/aidog`, and `aidog-*` folders under
   `~/Downloads` (where an unzipped portable build actually lands)

A folder is an install when it has `web/server.py`. A portable install also has
`runtime/python.exe` and is started with it (no PATH, no system Python); a
source install is started with `python3`/`python`. A healthy listener is always
preferred over starting anything — **the window never runs a second console**.

### When there is no brain

The install screen (`desktop/setup.html`) is a real page, not an error dialog:

- **choose the folder** — a directory picker, validated (the folder itself or a
  parent of one), remembered, then the boot is retried;
- **download the product** — opens `https://aidog.im/download` in the real
  browser (never inside the window);
- **retry** — for an install finished in another terminal.

It states the rule in one line: this window is a face, not a brain. No console
was started, nothing was modified.

Both `.exe` and `.app` are **unsigned**. SmartScreen warns once; Gatekeeper
refuses an unnotarised app until it is opened with a right-click.
`CSC_IDENTITY_AUTO_DISCOVERY=false` stops electron-builder hunting for a keychain
that does not exist, and `--mac` on Linux produces `.app` + zip but never a
`.dmg` (that target needs macOS).

The mac zips are written by `tmp/zip_app.py` with `ditto` semantics because
electron-builder's 7za target follows the Electron Framework's version symlinks:
one 223 MB binary stored three times, 367 MB where the app is 130 MB.

The shell is only a window: it loads `http://127.0.0.1:<port>/app` from the
console it attaches to, so the packaged binary and a browser tab render the same
files from the same origin.

## A lost key is not a dead end (car HUB-8, 0.5.167)

The first thing a new Windows user meets is the token door, and the owner hit
exactly the wall a beginner hits: the console said *"already configured — the
console token exists; paste it in the Access card"* without ever saying how to
**get** it, and the card's own paragraph was the only place the command lived.

Now:

- `GET /api/setup` reports `token_set` — **presence only**, the same fact
  `/api/secrets` already gives for that slot, never the value;
- the Access card always carries a recipe when a key exists, and the recipe
  follows the **store's own shape** (car HUB-8b, 0.5.168): a plaintext store is
  searched (`grep '^WEB_TOKEN=' "<file>"` / `findstr /B WEB_TOKEN "<file>"`),
  while an **encrypted** store — which is what this install has, and why the
  first recipe could never work — is read by the store's own reader
  (`python3 deploy/aidog_secrets.py shell-env --bare WEB_TOKEN`, or the
  install's `runtime\python.exe` on Windows);
- `GET /api/setup` names `secrets_state` (`plain` / `unlocked` / `locked` /
  `absent`) and hands over `token_recipe` — commands, never a value — and the
  folder arrives in both spellings (`.folder`, `.folder_win`), because a WSL
  console and a PowerShell window name the same directory differently;
- and when the store is **locked** (car HUB-8c, 0.5.169) the recipe also
  carries `passphrase` + `passphrase_env`: a locked store fails closed, so no
  command can produce a key until that one file is back on disk. "Restore the
  passphrase file" was a sentence nobody could act on; the card now shows the
  path and the variable that overrides it (still never its contents);
- a **409** from `CREATE MY KEY` paints the same recipe instead of repeating
  "it exists", and stops offering a button the server just proved wrong;
- the 401 line in Settings names the file, not just the folder;
- the desktop's own door names the file too (`/api/console` → `repo`), so the
  two surfaces tell one story.

The console never reads or echoes the secret: these are instructions, and the
gates (`KR1..KR15`) assert that no token value reaches the DOM — including the
legs that require an encrypted store to be handed the READER and never the
`grep`/`findstr` line (KR6b..KR6f), and the window's own door to name the reader
too (KR12).
