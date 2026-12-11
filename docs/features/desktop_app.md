# AiDog Desktop (car HUB-2->HUB-5, 0.5.162->0.5.165)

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
- **desktop `37/37`** — the Electron shell's own legs (repo/supervisor), with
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

## Packaged builds

| artifact | how it is made | what it is |
|---|---|---|
| `aidog-desktop-<ver>-win-x64.exe` | `npx electron-builder --win portable --x64` | the window as one portable file (no install, no admin) |
| `aidog-desktop-<ver>-mac-x64.zip` · `-mac-arm64.zip` | `npx electron-builder --mac dir --x64 --arm64`, then `tmp/zip_app.py` | the window as `AiDog Desktop.app`, both architectures |
| `aidog-portable-<os>.zip` | `deploy/portable/build.py --runtime <dir>` | the **console** with its own interpreter |

The Windows `.exe` is packed **after** the Windows portable folder is staged at
`desktop/console-win/` (gitignored): `electron-builder` copies it verbatim to
`<resources>/console`, so the window and the console it carries are always the
same build. `npm run pack:win:portable` fails loudly when that folder is absent —
a window that claims to carry a console and does not is worse than one that
never claimed it.

The first two are the window, not the console, and they say so:

- **The Windows build carries its own console** (car HUB-5, 0.5.165). The `.exe`
  contains a full portable folder at `<resources>/console`
  (`runtime/python.exe`, `web/server.py`, `VERSION`); on first launch the shell
  installs it into `<userData>/console` and runs `server.py` from there, then
  polls `/api/health` exactly like the Linux path. It runs from userData, not
  from the app bundle, because a portable exe unpacks to a temp directory that
  dies with the process — a console run in place would lose the model key, the
  sessions and every setting between two launches. A new `VERSION` re-copies the
  program and keeps the person: `state/`, `profiles/`, `secrets.env`,
  `web/settings.json`, `web/port.local` are filtered out of every refresh
  (`DATA_KEEP` in `supervisor.js`, asserted by a gate).
  An **already-healthy listener always wins** — the window never starts a second
  console, and a hostile one still fails the `WEB_TOKEN` challenge (W4-02) before
  the shell loads the origin.
  A Windows build that carries no console (a dev `--dir` pack, or a build from
  before 0.5.165) keeps the car-J answer: attach-only, one honest sentence naming
  the real options — start the console (portable `Start AiDog.cmd`, or `bash
  deploy/boot_services.sh` under WSL2) and reopen, or point `AIDOG_WEB_PORT` at a
  console already running.
- **macOS** attaches the same way, or spawns `python3 server.py` from the AiDog
  folder it can identify (`AIDOG_REPO`, a dev-relative dir, or a checkout it sits
  inside). The `.app` carries no interpreter yet: the arm64 binary cannot run on
  an x64 Mac, so a single bundle would have to pick one — shipping a
  Windows-only bundle this car and leaving macOS honest beats shipping an app
  that starts the wrong Python.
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
