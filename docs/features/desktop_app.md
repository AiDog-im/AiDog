# AiDog Desktop (car HUB-2->HUB-15, 0.5.162->0.5.176)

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
- **desktop `41/41`** — the Electron shell's own legs (repo/supervisor/install), with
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

## The first open speaks your language (car HUB-9, 0.5.170)

Every car before this one improved the product for a person who already knew
where things were. This one is for the person who has read nothing, and it
turned out to need three fixes, all of them about **the first screen stating
the truth in the reader's own language**.

**1. The language follows the browser.** The window, the console and the HUD
bar all resolved their language from `settings.language`, whose default was
`en` — so a Chinese machine opened in English, and the very first step a person
had to take (find the language button) was labelled in a language they may not
read. The precedence is now, in order:

1. an explicit `?lang=` (a shared link can pin one),
2. the choice this browser made with the language button (`localStorage`),
3. `settings.language`, **when it has ever been written**,
4. `navigator.language` — `zh*` opens in Chinese, everything else in English.

Rule 4 is resolved in the page, never in the settings file: a first read writes
NOTHING, so an untouched install stays byte-identical on disk. The gate asserts
this by counting the settings POSTs a first open makes (zero) rather than by
inspecting the file afterwards — a default that creates a setting is a shadow
write however harmless the value looks. The HUD additionally states the language
it is written in (`documentElement.lang`), so a screen reader pronounces the bar
the way the person set it.

**2. The window asks before it waits.** A first open with no console key showed
an empty presence scene with a key door that was one chip away. It now opens the
door on the first screen — a person with no key cannot use the window, so the
question is the honest first thing to say — and the sentence inside comes from
`/api/setup`'s own `token_set`, not from the page guessing:

| `token_set` | the door says |
|---|---|
| `false` (this folder has no key) | create one — the button mints it |
| `true` (the console already has one) | paste the existing key |
| unknown (the read failed) | the generic first-open line |

A real 401 still outranks all three: "the key you gave is wrong" and "you never
gave one" are different sentences, and only the server knows which is true.

**3. Three steps, one sentence each.** The same first screen states the three
things that make the window work — plug in a model, let me speak, pick your
layout and mode — one row each, and every row reads real state:

- the model row says **ready** only when `/api/setup` reports that endpoint
  `reachable`; otherwise it says it is not set yet and offers **GO**, which
  lands on the console's Settings view (`/?firstrun=1`) instead of telling a
  newcomer to go find it;
- the block steps aside the moment something has been said in the window (a
  first-run card that outlives its first run is clutter), and **HIDE IT** folds
  it away in this browser's own `localStorage` — the same rule as the voice-text
  toggle, never a settings write;
- it is not a live region: it is a block of text that never changes while you
  read it, so a screen reader announces nothing unprompted.

**A way back.** Entering the console from the window was a one-way trip: the
shell's "open console" only focused a window that may be behind the browser. The
console now renders a `← WINDOW` control when (and only when) it is running
inside the Electron shell, and a plain browser never sees it — the gate proves
both halves, including that the button really navigates to `/app`.

**Gates**: `test_first_run_lang` — 29 legs (FR-L1..FR-L29): zh console from a
zh-CN browser, a saved `settings.language` beating the browser, a button pick
beating both, an en-US browser unchanged, zero settings POSTs on a first read,
the Chinese window and HUD bar, the three door sentences, the three-step block
from real state, the localStorage fold surviving a reload, the block retiring
after a first message, GO landing on the console, the way back appearing only
inside the shell, and zero page errors throughout.

## The window reads the console (car HUB-10, 0.5.171)

Four fixes, all of them found by installing the build on a **real
Apple-silicon Mac** (macOS 26.5.2) instead of a browser fixture — and three of
the four are the same mistake in different clothes: *the window trusted its
first read forever.*

**1. A code block is a block again.** An answer that quoted code inside a fence
rendered as the raw characters — the header read ```` ``` ```` and the line
breaks were squeezed into spaces (a lone `0.5.171` in the middle of the
sentence). The four layouts now draw a fence as a real block, through **one
renderer** used by all of them (`fmtBody()` → `shapeA`/`shapeB`/`shapeC` and
the Studio's artifact pane):

- the body is **escaped verbatim** — whitespace is the content, so indentation
  and blank lines survive;
- an **unclosed fence mid-stream** shows the text before it and no backticks
  (the answer is still being written; the block is not a reason to swallow the
  sentence that introduced it);
- the two inline marks keep working beside it;
- the block is styled once (`.md-code`), so the four layouts cannot drift.

**2. Switching the language reaches the window you already have.** HUB-9 taught
the window to *start* in the console's language, and the window read the
setting **once, at boot** — so changing en/zh in the console left the open
window in the old language until a reload, and the HUD bar never followed at
all. The console now states its UI language on the two routes a window already
polls: `/api/status` (`language`, for the window) and `/api/health`
(`language`, for the bar). `followLang()` reloads the pack and repaints **only
on a real change**, so the poll stays quiet; an unset language falls back to the
browser's own (`navigator.language`), never to a settings write. Measured on
the Mac: 4 s after the POST the window was Chinese (title bar, orb sentence,
input placeholder, bar), and back in 1 s.

**3. The first screen quotes the server, not one item.** A stray service
answered 404 on the shipped gateway port, so `/api/setup`'s `model_endpoint`
said `reachable` while the install had no model key at all — and the first-run
steps said "ready". "Something answers" is not "a model answers me". The steps
now read `state.setupReady` = the server's own `ready` verdict (`null` when
the read failed, and `null` never counts as ready), which is the only fact that
means it.

**4. The macOS app actually opens.** The zip this project shipped for macOS was
**dead**: it was written by a walker that skipped directory symlinks, and the
Electron framework *is* a tree of them
(`Versions/Current → A`). `deploy/mac_zip.py` replaces that walker — `scandir`
explicitly, every symlink recorded, and `--verify` round-trips the whole
archive and resolves each component's own symlinks before it is called done.
Found by installing the build over SSH; the receipt is in
`docs/features/desktop_client.md` §9.2, which also records the two things this
session could **not** claim (opacity is visual-only, multi-monitor unexercised)
and one Electron 39 nuance (a script-initiated `window.close()` destroys that
window's webContents; the ⌘W / red-button path hides to tray correctly).

**Gates**: `test_window_body` — 9 legs (WB-1..WB-8, WB-5 per layout): a fenced
block is a block in all four layouts, the body keeps its own whitespace, the
inline marks still work, no fence character reaches the reader anywhere on the
page, the artifact pane quotes the same block, an unclosed fence mid-stream
still shows the text before it, and zero page errors. `test_lang_follow` — 7
legs (LF-1..LF-7): the window starts in the console's language, a switch
reaches an **open** window with no reload, the whole surface follows (not just
`html[lang]`), clearing the setting goes back to the browser's language, the
follow car writes no language of its own, zero page errors, and the HUD bar
follows too. Smoke **+5** (`hub10`): both routes carry the same string as the
settings document, an unset language is the empty string and never a guess, a
real switch shows up on the next poll of the same route, and neither answer
names a file.

## One window, one frame (car HUB-11, 0.5.172)

The owner opened the shipped build on Windows and on macOS and saw the same
class of mistake from both sides: the app was **inside a frame it had drawn
itself, inside the frame the OS had drawn** — on Windows a native window frame
wrapping three painted macOS traffic lights, on macOS two title bars stacked.

The cause was structural, not cosmetic: `createMainWindow()` asked for an
ordinary OS window, and `desktop/app/index.html` **also** drew a 38 px title row
(`.winbar`) containing three coloured dots with macOS' exact
`#ff5f57 / #febc2e / #28c840`. Two claims of ownership, one window. Which frame
a user sees is now decided once, per platform, and neither side guesses:

| Platform | Native frame | The row | Controls |
|---|---|---|---|
| macOS | `titleBarStyle: "hiddenInset"` + `trafficLightPosition {x:16,y:13}` | is the title bar | **none** — `.lights` reserves 74 px for the system's own lights |
| Windows / Linux | `frame: false` | is the title bar | minimize / maximize / close-to-tray, flat 38×38, drawn by the page |
| plain browser | none | is the title bar | the same three, wired to `window.close()` as the fallback |

**Why the platform, not a guess.** `desktop/preload.js` already knew
(`aidogShell.platform`); a tiny inline script in `<head>` copies it to
`document.documentElement.dataset.platform` **before first paint**, so the
correct control set is there from the first frame and never flashes the wrong
one. CSS does the rest: `html[data-platform="darwin"] .lights{display:block}`
and `.winctl` hidden there, the reverse everywhere else.

**Two things a frameless window owes the user**, both restored:
- the **double-click on the title bar** to maximize — Windows users reach for
  it reflexively, and it is the system's on macOS, so the handler is installed
  for every platform *except* darwin (`bindWindow()`); clicks on the buttons
  themselves are ignored.
- the close button means **hide to tray**, not quit — the same verb the tray
  menu already had, labelled from the pack (`hub.win.min|max|close`), never a
  hardcoded English word, and it keeps the product's one rule that quitting is
  an explicit act.

**Measured on the real Mac** (`outerHeight - innerHeight` on the shipped build):

```
before HUB-11   1280×860 window  →  innerHeight 778   native chrome 82 px
after  HUB-11   1280×860 window  →  innerHeight 811   native chrome  0 px
documentElement.dataset.platform = "darwin", #winCtl display none,
#winLights display block, width 74 px
```

Zero native chrome is the whole claim: one bar, the page's, with the system's
lights floating inside it.

**Gates**: `test_window_chrome` — 8 legs (WC-1..WC-8): no shell → the page
draws its controls; the labels come from the pack; a **win32** shell gets
Windows controls and not one mac dot; each control reaches its shell verb in
order (`min`,`max`,`hide`); a double-click on the row maximizes; a **darwin**
shell draws no controls at all, shows the 74 px lights reservation (and no
buttons in it), and does not claim the double-click; zero page errors.
Portable **+5**: `deploy/mac_zip.py` gets its own gate — a fake `.app` shaped
like an Electron framework proves the walker records the **directory** symlink
`os.walk` drops, a complete bundle verifies clean, the release command exits 0
on it, dropping `Versions/Current` is caught twice over (dropped link *and* the
dangling framework link), and a dangling bundle exits 1. A writer of release
binaries whose gate cannot fail is not gated.

## One click: the window installs the product (car HUB-12, 0.5.173)

HUB-7 settled the shape — the desktop is a **client**: it carries no console,
copies none, and never invents a second settings file. That ruling left one
honest gap, and the owner's standing instruction (“a novice must be able to
drive this”) is what made it worth closing: a person who has just downloaded
*the window* was told to download *the product*, unzip it somewhere sensible,
and then point the window at the folder. The person holding the newest artifact
was the one doing the most work.

So the install screen's first move now does the whole thing. `desktop/fetch.js`
(pure Node, injectable fs / downloader / extractor, so `node --test` can drive
every branch) fetches **this machine's** console artifact into `~/AiDog` — the
folder discovery already looks at first — and `boot()` continues into the normal
app. Nothing inside the app is a copy: what lands is the ordinary portable
folder, the same artifact a person could unzip by hand, so updates keep working
and there is still exactly one brain.

**Which artifact** is decided by platform *and* architecture, never by the
newest release's file list:

| Machine | Asset fetched |
|---|---|
| macOS arm64 | `aidog-portable-macos.zip` |
| macOS x64 | `aidog-portable-macos-x64.zip` |
| Windows x64 | `aidog-portable-windows.zip` |
| Linux x64 | `aidog-portable-linux.zip` |

The arm64 build *installs* on an Intel Mac and only fails when it launches —
precisely the shape of failure a novice cannot diagnose — so HUB-12 also
publishes a real Intel console (`docs/features/portable_build.md` §3/§4).

**The URL is a redirect**: `releases/latest/download/<asset>`. The window never
parses a release list, so shipping 0.5.174 requires no client change and no
client can be fooled by a stale index.

**Four decisions worth keeping:**

- **An occupied target is a refusal, never a merge.** This tool writes into a
  home directory and it is *not* the updater: `~/AiDog` with anything in it
  stops the install with a sentence that names the move that works (“choose it
  instead”). An *empty* `~/AiDog` is re-used.
- **The archive is judged before it is unpacked.** A proxy or a login page
  answering with HTML is caught by its first two bytes (`PK`), which is the
  commonest real failure of a 20 MB download behind a corporate network.
- **Unpack beside the target, then rename.** Same filesystem, so the product
  appears in one move or not at all; a half-download can never look like an
  install, and every failure path removes its own work folder.
- **Progress is the download itself** (`got`/`total` bytes streamed over IPC to
  the install screen, with its own `unpack` stage) — not a spinner that means
  “something”. A button that is downloading 20 MB silently for a minute is
  indistinguishable from a button that does nothing.

Extraction uses what the machine already has — `unzip` on macOS/Linux, and on
Windows `tar.exe`, which is bsdtar and reads zip natively (PowerShell
`Expand-Archive` as the second attempt). No npm dependency is added to the
shell for this.

**Gates**: desktop **+14** (`desktop/test/fetch.test.mjs`): the asset follows
the machine (an Intel Mac is never handed the arm64 build), the URL is the
release redirect, the target is `~/AiDog` (`USERPROFILE` on Windows), an
occupied target refuses **before** anything is downloaded, a full install
downloads → unpacks → renames the product into place with the stages in order
and the work folder gone, the second extractor is used when the first is absent,
an HTML error page is `archive` and says so, a failed download leaves no
half-install and never creates the target, an archive without `web/server.py`
is `no-product`, and an empty target is re-used rather than refused. Three
more legs drive the downloader itself against a loopback HTTP server: a real
body is streamed to disk with the byte count reported as it lands, the
`releases/latest/download` redirect is followed (which is what makes a new
release need no client change), and a 404 fails loudly with **no file created**
— nothing exists on disk before the archive is known good.
One language on that page at a time (**0.5.174**): the page carries its own
bilingual pairs and hides the one that is not current — but the decorative
subtitle style (`display:block`, small, muted) outranked the plain hide rule, so
the screen a person sees *before* the product exists printed an English title
with the Chinese subtitle under it and the English subtitle after that. The hide
rule is now `html[lang] [data-lang]` (it wins), the line styles come back only
for the language that shows, and IS-9b opens the page in an en-US context and in
a zh-CN context and demands exactly one language on screen in each.

## Two roads to the product (car HUB-13, 0.5.175)

`desktop/fetch.js` no longer has one download road. Measured on a real Mac:
`https://github.com/AiDog-im/AiDog/releases/latest/download/aidog-portable-macos.zip`
returned nothing (40 s timeout, twice) while `https://api.github.com/` answered
in 1.2 s on the same machine — and `api.github.com/repos/.../releases/assets/<id>`
with `Accept: application/octet-stream` delivered the identical 19,831,627 bytes
in 8 s. Networks that throttle or block the `github.com` name are a large
fraction of the people this button exists for, so:

| Road | What it does | Why it is there |
|---|---|---|
| `direct` | `GET releases/latest/download/<asset>` (follows the redirect) | no release list to parse; a new release needs no client change |
| `api` | `GET api.github.com/.../releases/latest` → asset **by name** → `GET .../assets/<id>` with `Accept: application/octet-stream` | a different host, the same bytes |

Rules: the direct road is always tried first and a success never touches the
API; the asset is still chosen by **this machine's** platform and arch, never by
the release's file list; each failed road removes its own partial file, and the
next road writes the same name. Both roads failing returns
`{reason:'download', detail:'direct: … | api: …'}` — the install screen keeps
its friendly sentence and prints that detail in a small monospace line
(`#why`), because "download failed" is not something a person or a helper can
act on.

Desktop gate **+5** (`desktop/test/fetch.test.mjs`): the direct road is tried
first and a success never reaches the API; the API road finishes an install the
direct road could not; both failing names each road and leaves no target and no
work folder; `apiDownload` resolves the asset **by name** through a loopback
server (asserting the `Accept` headers and the followed redirect); an asset the
current release does not list is refused with nothing written. Frontend **+1**
(IS-8b): a `download` failure keeps the sentence and fills `#why` with both
roads' reasons, with the button back in hand.

Frontend **+12** (`test_install_screen`, IS-1..IS-10 + IS-9b x2): the install button is the
first and only primary move on the page, the copy says where the product goes
and that it installs once, one click starts exactly one install and holds the
button, a second click cannot start a second download, the bar tracks the bytes
it is actually receiving, the sentence carries real megabytes, `unpack` is its
own stage (so the bar does not sit at 100% while nothing happens), an occupied
folder is refused and the button comes back, every sentence on the page exists
in both languages, zero page errors.

## The status area gets a small dog (car HUB-15, 0.5.176)

**Owner report (2026-12-13)**: after installing on a Mac, the menu bar showed
a logo "several logos wide and one logo tall". Nothing was wrong with the
artwork — that is the ruled 128x128 mark, untouched. The window handed the raw
128px file to `new Tray(path)`, and a macOS status item draws an image at its
own pixel size, clipped to the bar's height: 128 wide, 22 tall, one very fat
dog.

Two things were wrong, and only one of them was the width. The ruled mark is
drawn on the page's own white with **no alpha channel**, so even at the right
size it would be a visible white tile on a menu bar — and a near-black menu bar
in the dark appearance. `deploy/tray_glyph.py` derives
`desktop/assets/tray-glyph.png` from the same artwork (flood fill from the
border keys the page out, the halo and the dog stay, pixels otherwise
untouched); the artwork itself is not redesigned, because the owner ruled on
that image. That glyph is what the window hands to the tray.

The status area is a **size**, not a picture: `desktop/trayimage.js` builds the
image at the size the platform expects — **18pt on macOS** (plus a 36px `@2x`
representation, because every Mac since 2012 is retina and a 1x-only icon is
soft), **16px on Windows**, **22px on Linux**. `nativeImage` is injected, so
`node --test` proves the size and the retina representation without starting
Electron.

The same car stops the progress stream from being chatty: a 20 MB download
arrives in 16 KiB chunks, so ~1200 IPC messages and ~1200 renderer repaints.
`desktop/coalesce.js` keeps the newest payload and delivers at most one message
per 100 ms — **every stage change goes out immediately**, because a stage is an
answer, not a measurement, and the bar never runs backwards because the newest
bytes always win.

Desktop gate **+7** (`desktop/test/trayimage.test.mjs`): a mac menu bar icon is
18pt and every resize is bar-sized and square with `quality: best` (the
"hand the raw 128px file to Tray" defect cannot come back), the retina
representation is the 2x resize, Windows/Linux get their own sizes; coalescing
delivers many chunks as one delivery with the newest value, sends a stage
change at once instead of queueing it behind bytes, stays silent when nothing
is pending, and re-opens its window after each delivery so a later push is
never swallowed.

The glyph gets its own legs: the file is the mark (128x128, 8-bit **RGBA**, so
an alpha channel really exists), and `createTray` is proven to hand the tray the
glyph rather than the raw page-white file. Regenerating is deterministic:

```bash
python3 deploy/tray_glyph.py            # rewrite from the ruled mark
python3 deploy/tray_glyph.py --check    # 0 when the checked-in file matches
```

**Honest gap**: the macOS menu bar rendering itself was not re-observed — the
test Mac went offline the same day, and the status area cannot be reproduced
off a Mac. The fix is a size contract proven in tests; a visual confirmation is
still owed on that machine.
