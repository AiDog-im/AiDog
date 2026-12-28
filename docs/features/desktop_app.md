# AiDog Desktop (car HUB-2->HUB-15, 0.5.162->0.5.176)

> **Which desktop document is this?** This one is the **product**: what the
> window looks like, what it may say, and why it is not a second console. The
> **shell** — Electron, the build recipes, the door, the tray, the platform
> matrix — lives in [desktop_client.md](desktop_client.md). Neither replaces
> the other: a product decision here needs a shell fact there to be buildable,
> and a shell change there is only allowed if it keeps the sentences here true.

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

### The door to them (car HUB-23, 0.5.181)

**Owner's question (2026-12-14)**: “you say all four are implemented — so how do
I switch from D?” The answer was not good enough to say out loud: ⌘1–⌘4 (a
shortcut nobody is told about), one “switch to the deck” button that existed
only inside `studio`, and a `desktop` row in the console's CONVERSATION card —
three doors, none of them in the window a beginner is looking at. Four layouts
nobody can reach from the window are four layouts nobody has.

So the settings sheet — the door car I18N-1 made visible in every layout —
gained a **layout row, first**, above the model row:

- four chips in `MODES` order (`presence`, `cockpit`, `deck`, `studio` — the
  same order ⌘1–⌘4 press, and the everyday face first), each carrying a
  **24×18 picture drawn from the layout's own shape** (four CSS-ready SVG
  rects, not a screenshot that goes stale the first time a panel moves), the
  pack's name, and the pack's one-line description as its announced name and
  tooltip;
- the current one is in the blue wash with `aria-pressed="true"`; clicking any
  chip applies it **immediately** through the same `setMode()` the shortcut
  uses, which writes `desktop.mode` once — the picker is not a second writer;
- **the sheet stays open**, and the veil is only 13% dark, so the window behind
  it *is* the preview; the row's hint says so in the pack's words
  (`hub.b.set.layout.hint`): a person clicking a shape sees the shape change
  instead of guessing whether the click landed;
- the chips are ordinary buttons: Tab reaches them, Enter switches, and the
  label is a name (`Cockpit`) rather than a letter, because “layout A/B/C/D”
  is a design-document vocabulary and the product should not ask a beginner to
  learn it.

Copy: three new keys per pack (`hub.b.set.layout`, `.sub`, `.hint`); the four
names and descriptions were already there for the console's own cell.

**Gates**: frontend `+14` (`test_layout_picker`, LP-1…LP-14) — all four chips in
digit-key order with pack names and one SVG each, the current one pressed and
the others not, a 34px target per chip, the row's label/sub/hint from the pack,
one click switching `html[data-mode]` and the visible scene while the sheet
stays open, exactly one settings write carrying `desktop.mode`, Enter on a
focused chip switching too, the server's stored mode winning on the next launch
with the picker agreeing, the same picker in Chinese, and zero page errors.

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
before HUB-11   1282×860 window  →  innerHeight 778   native chrome 82 px
after  HUB-11   1282×860 window  →  innerHeight 811   native chrome  0 px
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

## One press, then hands off (car VOICE-1, 0.5.181)

**Owner's ask (2026-12-14)**: “click the microphone once, say three things,
never touch the keyboard again.” The shipped loop could not: the window asked a
person to press the microphone a **second** time to stop recording, and it
uploaded whatever it had — including a silent room — to `/api/stt`. So every
sentence cost two presses, and a silent press spent the engine on nothing.
Neither is a transcription problem; both are a *when* problem.

Three pure functions now decide the timing, in `desktop/app/voice.js` (a plain
script, loaded before `app.js`, exported to `node --test` the same way
`hudframe.js` is):

| function | input | answer |
|---|---|---|
| `createVad()` | one RMS per 50 ms frame | `quiet` · `speech` · `wait` · `end` · `short` · `idle` |
| `createBarge()` | the same energy while the answer plays | has a person started talking over it |
| `matchVoiceCommand()` | a transcript | does this phrase mean “give me the keyboard” |

**The timing, and why each number is there**

- **700 ms of quiet ends the sentence.** Long enough that a comma inside one
  sentence is not an ending; short enough that nobody waits for a button.
- **Under 300 ms of voice is thrown away.** A cough, a door, a chair. The
  recording is discarded *before* any upload — a silent room costs nothing, and
  the person is never told “I did not catch that” for audio that was never
  speech.
- **30 s of silence closes the microphone by itself** (nobody speaks, so the
  window stops listening rather than recording a room forever).
- **60 s is the longest one sentence may run**, so a stuck key cannot hold the
  microphone.
- **The noise floor is learned from quiet frames only.** A fan is not a voice,
  and a sentence must not raise its own threshold until it cuts itself off.

**The hands-free loop.** In voice mode the microphone reopens after the answer
is *spoken* — the loop waits for playback to end, not to start, so the window
never records its own voice. A rate limit or one bad decode retries by itself
(2 s / 0.8 s); a build with no engine does not retry, it leaves the mode and
says why.

**Saying it out loud is how you leave.** A transcript that matches
`stop listening`, `switch to text`, `stop`, `quiet`, or the Chinese equivalents
(close voice / stop listening / switch to typing / stop) is an instruction to
*this window*: it is not sent to the model, voice mode ends, and the
confirmation is spoken — the person asking for the keyboard is looking away
from the screen. Matching is **exact** on a squashed form (lowercase, no
punctuation, no whitespace), which is the whole point: “stop and say” contains
“stop” and must reach the model, while “stop.” must not.

**The choice is remembered in one place.** `settings.json` → `desktop.input`
(`voice` | `text`, the block that already carries `desktop.mode`), shipped as
`text`: nobody's microphone opens because a key was absent. The window writes it
when *the person* changes the mode (a click, Esc, or the spoken command) and
never when it merely reads it at boot — a first read must not create a setting.
An older console answers 400 to the key; that is one failed write, not a broken
window (the mode still holds for that launch).

**Interruption.** While the answer plays, an analyser-only microphone watches
for a person talking over it (three 50 ms frames above a much higher floor, and
the platform's echo cancellation keeps the speaker from hearing itself). On a
hit, playback stops and the ordinary loop reopens the recorder. Nothing is
recorded during playback.

**Gates**: desktop `+11` (`desktop/test/voice.test.mjs`) — silence is never an
utterance, a sentence ends 700 ms after the last word, a cough is discarded, a
silent room closes the microphone, one sentence cannot run forever, a loud room
is learned as noise while a real voice still lands, a voice that starts
mid-stream counts at once; barge needs three frames and resets on a quiet one,
and an echo-level signal never triggers it; the command table matches exactly
(“stop and say” does not), survives ASR punctuation/spacing, and refuses
non-strings. Console UI `+10` (`test_voice_handsfree`, VH-1..VH-10) — a
remembered voice mode opens the microphone on launch and the read writes
nothing, a transcribed sentence becomes one turn in the `voice` modality, the
phrase that asks for the keyboard leaves the mode without reaching the model,
the new modality is written once as `text`, an empty transcript is never sent,
and the shipped default is text. Smoke `+5` — `desktop.input` default, two
refusals (`loud`, `true`), a round-trip, and a partial write that keeps the
layout it did not name.

**Honest gap**: the microphone permission prompt and the speaker echo are
per-machine facts. The gains above are proven against the pure timing and a
stubbed device; a real Mac/Windows run of “say three things” is still owed by a
human in front of the machine, and macOS' own microphone indicator is the
evidence to look for.

## The answer, as something to read (car HUB-22, 0.5.181)

**Owner's ask (2026-12-14)**: “in ‘words on’ the reply shown is very limited —
it should show more text, and I should be able to scroll up and down for more.”
The one-orb window (design D) had one line for it:

```js
dLast.textContent = flat.slice(0, 42) + "…";   // forty-two characters
```

Forty-two characters of a whole answer, and no way to see the rest: the sharper
half of the owner's complaint was not the slice, it was that nothing could
scroll.

**Caption says WHEN, block says WHAT.** Two elements now:

- `#dLast` keeps its old identity — one short line, “Last answer · 3 min ago”,
  built from `hub.d.last.just` / `hub.d.lastAgo.when`, muted in words-off mode
  exactly as before.
- `#dWords` wraps it and `#dAnswer` carries the text: `width: min(100%, 600px)`,
  `max-height: min(34vh, 300px)`, `overflow-y: auto`, `white-space: pre-wrap`,
  its own thin scrollbar, `tabindex="0"` and an `aria-label` from the pack
  (`hub.d.answer.aria`) so a keyboard or screen reader reaches it.

**Readable text, not markdown source.** `readingText()` (a function in `app.js`
that depends on nothing but its argument, so the browser legs can call it
against real strings) strips what the reader cannot use — fences and their language line,
headings' hashes, quote markers, `**`/`_` emphasis — and keeps what they can:
paragraph breaks, list lines, and the code inside a fence. Bounded at 8,000
characters with an honest ellipsis when it cuts, because a 200 KB answer is not
a reading surface.

**What must not move.** The window repaints on a 10-second poll, and the first
version wrote `textContent` on every paint — which resets `scrollTop` to 0, so a
person reading the middle of an answer was thrown back to the top every ten
seconds. `paintWords()` writes the DOM only when the text actually changed
(`state.words` is the memory), and PW-6 proves a repaint leaves the reader
where they were.

**The fade answers a question.** `.more` puts a bottom mask on the block while
there is more below it, and it is recomputed on `scroll` (and on resize, and
after a write) — the fade is the only affordance that says “this scrolls”, and
it must disappear at the end or it is decoration that lies. Car HUB-24 made it
two-sided (`.above`): an answer is written top-down, so the block now opens at
its END and the TOP edge is the one that fades first; scrolling up flips it.
PW-4/PW-5 hold both halves.

**“Listen only” hides the words, not the answer.** `#dWords` takes the `.mute`
class as a whole — clip-rect visually hidden, still in the DOM, still in the
session, still read out by a screen reader. Losing the answer because the reader
asked not to *see* it would be a data loss dressed as a preference.

**Gates**: frontend `+11` (`test_presence_words`, PW-1…PW-11) — the whole
answer is in the block and it is longer than any slice; no `**`, no ``` and no
`## ` reaches the reader while paragraphs and fenced code's content do; the
block scrolls on its own (`scrollHeight > clientHeight`, `overflow-y: auto`); the
fade is on while there is more and gone at the end; a repaint leaves
`scrollTop` where it was; the block is `tabindex="0"` and named by the pack; the
caption says when in the pack's words; words-off hides the words and keeps the
answer; a Chinese window names the block in Chinese; zero page errors. Copy:
six new keys per pack (`hub.d.answer.aria`, `hub.d.answer.more`,
`hub.d.last.just`, `hub.d.lastAgo.when`, `hub.hud.autohide`, `hub.hud.dot`),
packs **3132** keys each.

## The newest thing first (car HUB-24, 2026-12-15)

Owner report: *“in every place with a conversation it always jumps to the very
top; I have to drag it down to the latest — shouldn't it show the most recent
content?”* and *“in the preview on the right the text has almost no line
spacing, the lines run into each other”*. Two reports, one defect seen from two
sides: the window was showing an **archive** of a conversation instead of the
conversation.

**Why it opened at the top.** `scrollTail(el)` kept the tail only while
`el.scrollHeight - el.scrollTop - el.clientHeight < 120`. That is a fine rule
for a reader who is already following a stream, and it is never true on a first
paint — `scrollTop` is 0 and the content is taller than the box. So the one
moment the rule mattered most was the one moment it could not fire.

The fix keeps a tailed conversation per element (`TAILED`), keyed by the
conversation itself (`conversationKey()` — the first message's stamp, or its
opening words when the server sends no stamp). A different key is a different
conversation: its first paint jumps to the last row. The same key is a repaint,
and there the old rule still holds — a reader who scrolled up to read history is
never yanked back. NF-1…NF-5 drive all three transcripts (cockpit, deck,
studio) plus a real conversation switch.

**Why the preview overlapped.** The pane wrote real sentences into
`.a-pv-l`, which is a 6px-tall **loading bar** — the skeleton drawn while an
answer is on its way. Six pixels of box for fourteen pixels of text, so every
line sat on top of the next. The bar is the right shape for “something is
coming” and the wrong shape for “here is what came”, so the two states are now
drawn differently: an answer is a paragraph at 1.7 leading, cleaned by the same
`readingText()` the reading block uses (a `##` or a `**` is wire format, not
writing), capped at 24 paragraphs with the rest **named** rather than silently
cut, and the bars survive only for the busy-with-nothing-yet state. NF-6…NF-12
assert the overlap itself (`next.top >= prev.bottom` for every pair), the leading,
the cleaner, the name for the rest, and the bars in the one state they belong.

**Gates**: frontend `+15` (`test_newest_first`, NF-1…NF-14) · packs **3132**
keys each (one new: `hub.a.pvMore`).

**Honest gap**: the tailed key is the first message, so a conversation whose
first message is edited in place (a rename, not a new turn) would be read as a
different conversation and would jump to its end once. Nothing in the product
edits a first message today.

**Honest gap**: 8,000 characters is a policy, not a measurement — nobody has
yet read a real long answer in the presence window on a small display, and the
`34vh` cap is the number to revisit if the block crowds the orb.

## The layout, chosen from the console (car HUB-19, 2026-12-15)

Owner's ask: *“the four layouts are only switchable from inside the window —
let me choose it in the console too.”* Setting up somebody else's machine, or
working in the console all day, should not require opening the window to pick
what it opens in.

**One key, two doors.** The console's new Settings card (`#deskCard`) writes
`desktop.mode` — the **same** value the window's own layout buttons write. There
is no second setting and no second store: the four words are the server's closed
set (`presence | cockpit | deck | studio` in `web/server.py DESKTOP_MODES`), and
a typo is refused with its own sentence rather than silently leaving the window
with no shell.

**Two memories, one rule.** A window now remembers the layout in two places:
this machine's `localStorage` (what it showed last launch) and the settings
block (the shared answer the console writes). Which one wins is a single pure
function in `desktop/app/layout.js`, so the rule can be proven without Electron
(`desktop/test/layout.test.mjs`, 6 legs):

| saved (this machine) | server (console) | result |
|---|---|---|
| `cockpit` | `studio` | `studio` — the shared answer wins |
| `deck` | *(absent/unreachable)* | `deck` — the window opens where it was |
| `flying` | `Deck` | `presence` — a typo is ignored, never repaired by guessing |
| `deck` | `flying` | `deck` — the invalid side is simply absent |

**A window that is already open follows.** Coming back to the window (focus or
visibility) re-reads that one key, throttled to 5 s, and switches with the
announcement `Layout: Deck` — but **never writes back**, so two open windows
cannot ping-pong each other. This is the honest difference the card states in
words: *an open window follows when you next click into it; a closed one opens
in this layout next time.*

**What the card does not do.** It writes exactly one key per pick (never the
whole settings document — a card that rewrote four blocks to change one would
be a shadow writer), it shows the stored word rather than a guess (an unknown
stored value renders the shipped default `presence`), it puts the select back
to the stored word when the server refuses (a select holding a value the store
does not hold would promise a layout nobody chose), and with no console token it
asks for the key and sends nothing.

**Gates**: frontend `+10` (`test_desk_card`, DK-1…DK-10: the card and its
pack-named four options in the window's own order, the stored choice prefilled,
one pick writing `{"desktop":{"mode":…}}` and nothing else, a refusal repeated
verbatim with the select reverted, an unknown stored word falling back on a
fresh launch, the token-less console, and the zh pack) · desktop `+6`
(`desktop/test/layout.test.mjs`) · packs **3132** keys each (nine new: `desk.*`
and `hub.mode.followed`).

## The preview pane reads what it shows (car STUDIO-1, 0.5.181)

The Studio layout has always listed the files a turn touched, and beside them it
said the sentence that made the empty pane honest: *the full text stays in the
console; this window never renders a file it did not read.* True — because the
pane rendered nothing. The owner's complaint was the other half of that
sentence: **a file list you cannot look into is a receipt, not a workspace.**

So the pane now reads. Once. From one route, with one guard, and it says
afterwards exactly how much of the file it got.

**The route.** `GET /api/studio/file?path=<relative>`, Bearer-gated like every
other private read (`_require_token()`), answered by `mycore/filepeek.py`:

| Refusal | Code | Why it exists |
|---|---|---|
| `""`, `>`400 chars, NUL, `/…`, `C:…`, `//host/share` | `bad-path` 400 | an absolute path is a map of this machine |
| `..` that leaves the tree | `outside` 400 | the classic `../../.ssh/id_rsa` |
| a symlink resolving outside a root | `not-found` 404 | *resolved* paths are what get checked, so a link cannot smuggle one out |
| a suffix not allowlisted | `not-text` 415 | policy, answered **before** the disk is touched — so an absent `.png` gets the same sentence as a present one and cannot be used to probe the filesystem |
| a NUL byte in the first 8 KB | `not-text` 415 | a binary file wearing a text name is still binary |
| a file past 64 KB | *(no refusal)* | it is **cut and says so**: `truncated`, with the whole `bytes` beside `shown` |
| anything else that fails to read | `not-readable` 503 | a read face reports; it never 500s |

**Two roots, and only two.** The project tree (`REPO`) and this profile's state
root (`MYCORE_STATE_DIR`). A preview is not a licence to read `~/.ssh`, and the
answer never carries an absolute path — the caller already knows the relative
one it asked for.

**The window's half.** `loadPreview()` in `desktop/app/app.js` keeps three
rules. A stale answer never paints: a sequence number is compared twice, because
clicking two files quickly is the ordinary way to make a fast answer arrive
late. A refusal is the **server's** sentence, not a client guess — the server
owns the guard, so it owns the words. And file text is painted with
`textContent`, never `innerHTML`: a preview that can become markup is a second,
quieter way to render something nobody read. With no console key the pane says
so (`hub.door.first`) rather than showing an empty box.

**What it deliberately does not do.** No syntax highlighting (it would mean
importing a highlighter into a window whose whole argument is that it carries
little), no editing, no file listing beyond the turn's own touches — the pane is
still not a file manager — and no read outside the two roots.

**Gates**: core `+25` (`test_studio_preview`, 25 legs: the module serving a real file
whole, seven refusals by name, a symlink followed *and* refused, a NUL byte
refused by content whatever the suffix, an unlisted suffix refused while absent,
the cap cut with the true size beside it, no absolute path in the answer, then
the route itself — no key, with key, `..` repeated, no path, `POST` absent — and
four source-inspected legs on the window: the encoded call, `textContent`, the
double seq check, the server's sentence) · packs **3159** keys each (three new:
`hub.c.preview.facts`, `.cut`, `.reading`; and `hub.c.preview.console` relearned
its meaning — *read live from the file, not from this window's memory*).


## Car HUB-29/30 (0.5.188) — a window that does not spend tokens by itself

Owner reports closed in this car:

- **Voice engines are choosable in the window itself.** The settings sheet
  gained the same two Media choices as the console: voice input
  (`stt_engine`: auto/SenseVoice/Whisper) and voice engine (`tts_engine`:
  edge/BYOK), written through `/api/settings` `media`.
- **Always-listen is explicit and OFF by default.** A previously remembered
  `desktop.input = "voice"` no longer reopens the microphone at launch: the
  new `desktop.auto_listen` boolean (default `false`) is the only switch that
  lets ambient sound become transcribed turns and model spend. The switch is
  present in the Desktop settings sheet, the console's Model card and the
  AiDog Desktop card, and turning it off stops an active voice loop. The
  hard-coded `mimo-v2.6-flash` default remains only the unconfigured-kernel
  fallback; the automatic spend was the voice loop.
- **Update results are actionable.** The Desktop update note now carries the
  same primary action as the console (UPDATE NOW; one click runs apply on git
  installs or stage + activate + restart on portable folders, then self-updates the shell), with localized status/progress; the settings
  sheet also has a Check-for-updates door.
- **Chat views open on the newest message.** Hidden layouts no longer poison
  `scrollTail` with a zero-height measurement; entering any transcript view
  tails to the last message. The console Chat view follows the same rule.
- **Language reaches the tray and menu.** Both `/app` and the HUD send
  `setTrayLang` with the current pack, and the HUD menu is resolved from the
  current pack each time it opens.


## Automatic upgrade + startup controls (0.5.190) — car VOICE-5

The Desktop settings sheet now carries "Update automatically when opened"
(`#bAutoUpdate`, default ON) and "Start AiDog Desktop with my computer"
(`#bAutoStart`, when the shell bridge is present). The console's AiDog Desktop
card mirrors both (`#deskAutoUpdate` / `#deskAutoStartRow`). With auto-update
enabled the window opens directly into the upgrade flow on a new release:
download progress in the update panel, in-place product activation, then the
Electron shell self-update helper relaunching the app. Manual progress shows
the same phases with a percentage bar. See `desktop_client.md` for the shell
helper contract and the one-time 0.5.190 bootstrap note for older shells.


## Startup verification and folder-switch guard (0.5.218)

- **Encrypted credential store**: `desktop/secretstore.js` reads the product's
  `secrets.env` in both formats — plain text and the CKX `SAFE` container
  (v2/v3, PBKDF2-SHA256 + AES-256-GCM) decrypted in memory with the same
  out-of-tree passphrase file the console uses. The health-signature check
  therefore still proves the local listener knows `WEB_TOKEN` on installations
  that enabled encrypted storage; an encrypted store that cannot be unlocked is
  refused (fail-closed) instead of falling through the "no token yet" skip.
- **Folder-switch guard**: `desktop/datadir.js` records the folders this window
  has successfully attached to (`<userData>/data-dirs.json`, bounded to five).
  Before switching to a different folder that holds no console data while a
  previously used folder still holds settings/secrets/sessions, the shell names
  the old folder and asks (default: use the previous folder). Explicit folder
  picks (`shell:choose-install`) show the same warning. Nothing is deleted.
- Pure Node tests cover the encrypted reader (v3 round-trip, wrong password,
  missing passphrase, locked verifyConsole refusal) and the data-folder
  history/summary (desktop 192/192).
  White-window guard (v0.5.235, report 2026-12-28): on Windows the shell
  starts with `app.disableHardwareAcceleration()` unless `AIDOG_HW_ACCEL=1`
  (some GPU drivers and remote sessions painted the window solid white),
  renderer crashes/load failures are appended to `<repo>/state/desktop.log`
  and a crashed renderer reloads up to 3 times; Windows content exclusion
  moves to a capture-time `SetWindowDisplayAffinity(0x11)` toggle in the
  screenshot helper (restored right after the grab) so `setContentProtection`
  is only applied on macOS.
