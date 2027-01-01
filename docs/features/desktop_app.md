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
  history/summary (desktop 200/200).
  White-window guard (v0.5.235, report 2026-12-28): on Windows the shell
  starts with `app.disableHardwareAcceleration()` unless `AIDOG_HW_ACCEL=1`
  (some GPU drivers and remote sessions painted the window solid white),
  renderer crashes/load failures are appended to `<repo>/state/desktop.log`
  and a crashed renderer reloads up to 3 times; Windows content exclusion
  moves to a capture-time `SetWindowDisplayAffinity(0x11)` toggle in the
  screenshot helper (restored right after the grab) so `setContentProtection`
  is only applied on macOS.


## Camera page and on-demand preview (SSOT Phase B, E-VIS-1, 2026-12-29)

`/app/camera.html` is the on-demand local camera surface (also openable from
the simple home's Camera link):

- **Off by default**: no `getUserMedia` on load; the page shows `Camera is
  off` until the person clicks Start camera. In Electron `shell:open-camera`
  opens a dedicated `AiDog Camera` window (hidden on close, not destroyed);
  plain browsers open the same local page.
- **Local preview**: `getUserMedia({video, audio:false})` → `<video>` preview;
  a visible badge says `Camera is on — closes when you're done`. Start/Stop
  controls show only while relevant; Stop stops every track, clears the
  video, hides the badge and returns to `Camera is off`.
- **Still capture**: Take photo draws the current frame to a canvas and shows
  a JPEG snapshot with an explicit Save photo link (no automatic disk write,
  no upload; frames stay in the page). A best-effort brightness check gives
  one plain hint (`Too dark — move closer or add light.` / `Too bright — avoid
  direct light.` / `Looks clear.`).
- **Honest failures**: permission denied, no camera found, no camera API are
  three separate plain sentences; the page remains off with no privacy badge.
- **Copy**: 17 short en/zh keys (`cam.*` + `home.camera`, packs 4002); source
  has no CJK.
- Tests: `test_camera_page` (CV-1…CV-5) covers the untouched-off start, real
  Start/Stop with a stubbed stream/track, permission denial and Chinese copy
  with zero errors. Frontend gate is 1536/1536; desktop suite unchanged
  200/200 (new `cameraWin`/`openCamera` bridge is syntax-checked in main and
  preload).


## Local QR scanning in the camera page (SSOT Phase B, E-VIS-2, 2026-12-29)

When the camera preview is active, `camera.js` continuously grabs a small
frame (max 480px wide) into the offscreen canvas and decodes it locally with
the vendored jsQR 1.4.0 (`desktop/app/vendor/jsQR.js`, Apache-2.0, license
shipped beside it; no CDN/network). A centered scan frame overlays the
preview; on the first decoded QR the scan loop stops, the frame hides, the
plain status says `QR found` / `已扫到二维码`, the decoded value is kept only
in the page (`data-value` on `#camQr`) and a `Scan again` / `再扫一次` button
restarts scanning. No frame or decoded value is uploaded or written to disk;
Stop/Close clears the scanning state and releases the camera.

Test: `test_camera_page` CV-6 stubs the decoder and proves the result text,
value, hidden scan overlay, Scan again and zero errors (CV-1…CV-6, frontend
gate 1536/1536).


## Explicit camera vision question (SSOT Phase B E-VIS-3, 2026-12-29)

After taking a photo, the camera page offers an explicit **Ask AiDog**
control with an optional question and the plain privacy note "Only this one
photo is sent to your configured model. It is not saved." Nothing is sent
while previewing or scanning. `POST /api/camera/see` (Bearer) accepts one
JPEG/PNG data URL (<=4 MB decoded), requires the console token, validates the
mime/magic bytes, and passes the in-memory bytes to
`screensense.describe_image()` — no disk write, retention `none`, and the
image is never logged. The page shows the answer, or an honest line when the
model cannot read images (`vision_rejected`), the answer is empty, the token
is missing, or the call fails.

Tests: frontend `test_camera_page` CV-7/CV-8 (Ask button appears only after a
still, one explicit request carries Bearer + data URL, answer rendered);
core `test_camera_vision` (in-memory image turn, text-only rejection,
bad/large input); smoke checks 401 without Bearer and 400 for non-image body.


## Desktop takeover runtime core (SSOT Phase C, E-SKY-1/2/4/8)

`mycore/computer_loop.py` is the pure, adapter-driven observe → plan → act →
verify backbone for desktop takeover:

- every action is bound to the exact observation id/epoch and window it was
  planned from (a changed observation refuses stale planning);
- sensitive windows/titles (password managers, keychain/credential managers,
  banking/payment/checkout, system security/UAC, wallet seed) are blocked
  before any input injection;
- user activity (`notify_user_activity`) cancels injections immediately,
  marks an in-flight step interrupted/uncertain, pauses the job, records the
  yield latency and restores focus; `resume()` re-observes and continues
  without repeating completed steps;
- `steer(text)` keeps completed history and feeds the new goal to the next
  planner pass; cancelled uncertainty is recorded, never replayed;
- the journal (`state/computer/job.json`, mode 0600) is written BEFORE each
  dispatch, marks exceptions/timeouts `uncertain` (no automatic retry), and
  stores only action digests/text length + hash prefix, never raw typed text;
- completion is evidence-gated: `verify_task` false/absent yields
  `unverified`, never success; every step records its observation id, epoch
  and result digest, and focus returns to the pre-job window on exit.

Tests: core `test_computer_loop` (observe-bound actions + journal 0600 +
no raw text, sensitive-surface block, yield/resume without duplicates,
unverified completion, steering, uncertain failure without replay).


## Desktop takeover adapter (SSOT Phase C, E-SKY-1/8 slice 2)

`mycore/desktop_takeover.py` bridges `TakeoverJob` to the existing local
desktop tools while keeping every side effect injectable for tests:

- `DesktopAdapter.observe()` captures a local screenshot, hashes its bytes
  into `screenshot_digest`, and reads up to 80 accessibility rows via Eyes
  (window/title/elements only; screenshot bytes are never logged or sent).
- `act()` routes click / double / right / middle-click, scroll, key combo,
  text typing, wait, screenshot, focus_app / launch_app and bounded drag
  (rejects drags beyond `max_drag_px`); unknown kinds and unavailable
  backends fail honestly.
- `cancel_injections()` bumps the generation guard and calls
  `desktop_input.release_inputs()` so held modifiers/buttons are released;
  `human_input_since(marker)` compares `desktop_input.input_marker()` without
  reading any keystroke content.
- `restore_focus()` validates the app name and reactivates the pre-task
  window; `preflight()` reports backend/permission/marker availability
  without injecting anything.
- Combined with `TakeoverJob`, sensitive windows (password managers, banking,
  keychain, system security) block before any mouse/key call, focus returns
  on completion and user activity releases inputs immediately.

Tests: core `test_desktop_takeover` (action routing, text handoff, drag bound,
marker-based human detection, sensitive-window block, focus restore and
release on yield).


## Takeover service and HTTP control (SSOT Phase C, E-SKY-1/4/8)

`mycore/takeover_service.py` wraps one active takeover job with a model
planner and control surface:

- `plan_with_model()` sends a bounded observation (window/title, up to 50
  accessibility rows, last 8 step summaries, goal, completed step ids) to
  the configured chat model and accepts ONLY one JSON object: `{"done":
  true}` or `{"action": {kind, ...}}` for the allowlisted action kinds
  (fenced JSON tolerated; unknown kinds refused with `PlannerError`).
- `TakeoverService` keeps one job (`start`, `status`, `pause`, `resume`,
  `cancel`, `steer`), runs it on a daemon thread, waits on resume while
  paused, cancels/releases inputs on operator cancel, and exposes job
  steps/evidence/audit/uncertainty. Job journal stays under
  `state/computer/job.json` (0600); raw typed text never appears there.
- HTTP: `GET /api/computer/takeover` returns status; `POST` is Bearer:
  `action=start {goal, max_steps?}` requires `computer_use.enabled` (else
  409 `computer_use_disabled`), `status`, `pause`, `resume`, `cancel`,
  `steer {text}`. Only one job may run at a time.

Tests: core `test_takeover_service` (planner JSON parse/done/unknown kind,
sync service completion + evidence + focus restore, invalid start/control
refusals); smoke checks idle status, 401 without Bearer, read-only status.


## Takeover visual overlay: golden edge glow + execution bar (SSOT Phase C, E-SKY-3)

The desktop shell now hosts two always-on-top, non-focus-stealing overlay
windows driven by `takeoverState` from the console renderer:
- **glow**: full-display transparent window with a golden edge border/inset
  glow (`body.glow`), click-through (`setIgnoreMouseEvents(true)`), never
  focusable;
- **bar**: compact top-center window (`body.bar`) showing the localized
  task state (working/paused), `Step n of m`, current action kind, and
  Pause/Continue/Stop buttons. Buttons send `takeover:control` to the shell,
  which forwards `shell:takeover-control` to the console; the console calls
  `POST /api/computer/takeover` with Bearer and republishes state.
The overlay hides automatically when the job is inactive; a done job hides
the Stop button. New locale keys: `tout.working`, `tout.paused`, `tout.step`,
`tout.pause`, `tout.resume`, `tout.stop` (packs 4002).

Tests: frontend `test_takeover_overlay` TO-1…TO-5 (running/paused bar states,
resume/stop buttons forwarding, golden glow styles + hidden bar, zero page
errors; frontend gate 1536/1536).


## Human-first yield monitoring (SSOT Phase C, E-SKY-2)

`TakeoverService` now runs a 50 ms watcher while a job is active: it compares
the OS input timestamp (`desktop_input.input_marker()`) with the timestamp
recorded right after AiDog's own synthetic action (`DesktopAdapter.
note_action_done()`). A newer timestamp means a person touched the machine,
so the adapter releases held inputs, calls `cancel_injections()`, marks the
in-flight step uncertain and pauses the job before the next injection. No
keystroke content is read or stored. `POST /api/computer/takeover` accepts
`action:"yield"` for an explicit yield; `resume` resets the baseline marker
to the moment the person clicked Continue. The job loop also checks the
marker before planning/dispatch so direct callers get the same protection.

Tests: core `test_desktop_takeover` verifies marker-based yield pauses before
the next click, resume continues without duplicating completed steps.


## Voice steering for takeover (SSOT Phase C, E-SKY-4)

While a takeover job is active or paused, a voice transcript handled by
`POST /api/voice/session {action:"transcript"}` first passes through
`takeover_service.voice_command()`:
- stop/cancel words (停止/别做了/取消/stop/cancel/abort) → `cancel`;
- pause words (暂停/等一下/先停/pause/hold on) → `pause`;
- resume words (继续/接着做/continue/resume) → `resume` (or `steer` if the
  job is already running);
- pause word while already paused toggles to `resume`;
- any other non-empty utterance → `steer` (changes the goal for the next
  planner pass; completed work is preserved).
The HTTP answer carries `handled:"takeover"` and the action; the streaming
voice client skips the thinking state and shows a short plain confirmation
(stopped / paused / continuing / changing). Explicit stop/pause also releases
held inputs through the takeover service.

Tests: core `test_takeover_service` covers command classification; locale
keys `voice.vf.pauseDone/resumeDone/stopDone/steerDone` added (packs 4002).


## Close-to-tray choice, Space mute and Esc stop (SSOT Phase C, E-SKY-5)

- `desktop/traychoice.js` + main-window close handler: the first close asks
  once "Keep in tray / Quit" and remembers the answer in
  `userData/tray-choice.json`; later closes follow it (tray default hides and
  explains once; quit calls `quitApp()`). Setup screen still always quits.
  Pure file helpers are covered by desktop `traychoice.test.mjs`.
- Voice screen keys: Space toggles mute/resume only when the target is not an
  input/textarea/select/contenteditable; Escape stops the active voice
  session. New keys `voice.vf.muted`, `voice.vf.esc` (packs 4002).
- Desktop tests 200/200; frontend `test_voice_space_mute` SP-1…SP-4 passed
  (frontend gate 1536/1536).


## Startup/upgrade progress check and page (SSOT Phase C, E-SKY-5)

`mycore/startup_progress.py` runs fixed stages (`environment`, `memory`,
`model`, `services`, `ready`) with per-stage timing, bounded plain detail and
repair hints. Failures stay failed (`ready:false`); an explicitly skipped
stage is reported as `skipped`, never as success; exception details only show
the exception type, never raw text. No network calls or credentials enter
the report.

- `GET /api/startup[?skip=id,...]` returns `{ok, ready, failed, skipped,
  steps:[{id,label,status,ms,detail,repair?}], total_ms}`.
- `desktop/app/startup.html` + `startup.js` render the stages with timings,
  status chips, repair text for failures, Try again and Skip buttons, and a
  ready/needs-attention verdict; language follows the console pack.
- Keys `startup.*` (15) added, packs 4002.

Tests: core `test_startup_progress` (ordered timings, failure repair hints,
skip not success, exception text never leaked); smoke GET shape; frontend
`test_startup_page` ST-1…ST-4 (failed repair row, Skip refetch, Try again,
Chinese copy; frontend gate 1536/1536).


## Employee team rooms backend (SSOT Phase C, E-SKY-7)

`mycore/teamrooms.py` (state `state/teamrooms.json`, mode 0600, bounded):
- employees: name/role/skills/tools/model/temperature (0..2, validated)/
  thinking_depth (`off..max`), independent updates, status idle/working/failed;
- rooms: 2..8 members (employees or external guests), coordinator, max_turns
  1..24, bounded message log (200), turns limit, open→closed; removing an
  employee in an open room is refused;
- `run_room` performs a bounded round-robin discussion via an injected
  speaker function; worker exceptions append a system line and record only
  the error code, and the room stays open/needs_owner until the coordinator
  calls `finish_room` with a real delivery (never faked);
- HTTP: `GET /api/teamrooms` lists employees/rooms; Bearer `POST
  /api/teamrooms` actions `add_employee`, `update_employee`,
  `remove_employee`, `create_room`, `post`, `finish_room`, `get_room`.
Tests: core `test_teamrooms` (params, rooms/external guests, bounded run with
worker failure, coordinator-only delivery, 0600 state); smoke checks GET
shape and 401 without Bearer.


## Team rooms card (SSOT Phase C, E-SKY-7 UI)

Settings → Team rooms card (`#teamCard`, general group, Advanced tier):
- lists helpers with name/role/status (`idle/working/failed`), temperature and
  thinking depth; add helper with name + optional role (Bearer POST);
- lists rooms with turns/max_turns/status; Open calls `get_room`;
- room view shows recent messages, lets the owner post a message, and shows
  the close result; Finish with this result calls `finish_room` as
  coordinator and then displays the delivered text (no finish form after
  closed);
- errors are short plain status lines; empty lists explain themselves.
Keys `team.*` added (packs 4002). Frontend `test_team_card` TT-1…TT-6
(helpers, open room, post + coordinator delivery, Bearer on every write,
zero page errors, Chinese copy; frontend gate 1536/1536).


## Team room model speakers and coordinator delivery (SSOT Phase C)

`mycore/teamrooms.py` adds `run_room_model(room_id, task, client_factory=None,
max_rounds=2)` and `finish_room_model(room_id, client_factory=None)`:
- each employee gets its own client config derived from the base model
  config with its own model (if set) and temperature; the system prompt
  carries name, role, skills, temperature and thinking depth; the user
  prompt carries room title, task, recent messages and last text;
- replies are parsed from the chat response; a `DONE:` prefix marks a
  worker's turn as complete; model errors flow through `run_room` as system
  failure lines (error type/code only) and never fake a result;
- only the coordinator employee asks its model for the final delivery;
  an empty/failed reply raises `delivery_failed` and leaves the room open.
- HTTP Bearer actions `run_room {room_id, task, max_rounds?}` and
  `finish_room_model {room_id}`.

Tests: core `test_teamrooms` covers per-employee prompts, bounded run,
coordinator delivery and failed-delivery refusal.


### Team rooms: run, coordinator delivery, external invite (UI)

The team room view now adds a task field with **Run team** (`run_room`) and
**Coordinator delivers** (`finish_room_model`) buttons, an optional external
agent name field on the room creation row (`external:[{name, role}]`), and a
Show all / Show less toggle when a room has more than 6 messages. All writes
stay Bearer-authenticated; the closed room shows the coordinator delivery
and removes the forms. Keys `team.run/taskPh/coord/running/ran/showAll/
showLess/extName` added (packs 4002). Frontend `test_team_card` TT-1…TT-7
now covers run + coordinator delivery through the fixture (frontend gate
1536/1536).


## App recipes and real launch (SSOT Phase C, E-SKY-6)

`mycore/app_recipes.py` builds inspectable step lists for common desktop
tasks, executed by the same TakeoverJob (sensitive-surface block, yield,
journal, approvals, evidence):
- `build_note_recipe(app, text, platform, save_path?)` — launch, wait,
  focus, new document (`Mod+N`), type text; optional Save As (`Mod+Shift+S`),
  path text, Enter, and a file-exists verifier (non-empty file) for
  evidence-gated done. Mod = Cmd on macOS, Ctrl elsewhere.
- `build_music_recipe(app, query, platform)` — launch, wait, focus, search
  (`Mod+F`), type query, Enter, wait; no built-in verifier so an unverified
  run honestly ends `unverified` unless the caller supplies one.
- `planner_from_steps()` turns a recipe into a TakeoverJob planner; sensitive
  app names (password managers/keystore) and injection-like names are
  refused before building.
- `DesktopAdapter` now launches apps through the OS launcher
  (`Start-Process` on Windows, `open -a` on macOS) instead of only focusing
  an existing window; focus remains a separate action.
Tests: core `test_app_recipes` (step shape, refusals, note run + file
verifier, music unverified gate, invalid launch name).


### Chat file preparation and image-adjust recipes

- `build_chat_file_recipe(app, target, path, platform, search_combo?)` works
  with whichever chat app the owner uses (Telegram, Feishu, WeChat, Signal,
  Slack, ...), validates target and a non-empty local file, builds safe
  preflight steps to launch/focus that app and open the chat (`Mod+F` or the
  supplied search combo + target + Enter), and returns
  `approval_required:true`, `approval_summary:"Send file <name> to <target>
  via <app>"`, `pending_visual_step:"attach_file"`, `verify_task:None`. It
  never attaches or sends automatically; running it ends `unverified` and
  leaves the attach/send action for explicit approval + visual confirmation.
- `build_image_adjust_recipe(app, path, menu_actions, platform, save=True,
  verify=True)` validates an existing image and bounded safe menu actions
  (key/text/click/double/right/wait), hashes the file before the run,
  builds launch/open-file (`Mod+O` + path + Enter), menu steps, optional
  save (`Mod+S`), and only reports done when the saved file's hash changed.
Tests: core `test_app_recipes` covers both (chat no-send metadata, image
hash-change verification, missing file and bad menu step refusal).


## Continuous perception frames (SSOT Phase C, E-SKY-9/10)

`mycore/live_perception.py` provides an in-memory perception stream for
screen-aware actions:
- each `capture()` stores only a bounded summary: window, title, screenshot
  digest (`screenshot_digest`) and up to 80 `{role, name}` accessibility
  rows; raw image bytes or extra fields are dropped;
- every frame has a monotonic `frame_id` and an `epoch` that increments only
  when the window/title changes (so approvals/actions can bind to the exact
  observation epoch); `changed` marks transitions;
- a bounded ring keeps the newest 30 frames (configurable up to 200);
  `since(frame_id)` returns newer frames; `pause()/resume()` stop/continue
  capture; `status()` reports sensitive-surface matches using the same
  blocked-word list as the takeover loop;
- no disk writes, no network calls, no logging of content.
Tests: core `test_live_perception` covers ids/epoch/changed, bounded ring and
since, sensitive flag, pause/resume, summary-only storage.


## Real-time action safety gate (SSOT Phase C, E-SKY-8/11)

`mycore/safety_gate.py` evaluates every action before the takeover loop
journals or dispatches it:
- blocked kinds (`seed`, `private_key`, `export_password`,
  `clipboard_read`) and sensitive surfaces (password managers, banking,
  keychain, system security) are refused;
- stale observation id/epoch is refused (`stale_observation`);
- typing into a secret/password field (role Password/secret, focus_role,
  secure_input or secret-named focused element) is refused
  (`secret_field_blocked`);
- coordinate actions validate integer x/y and screen bounds when the
  observation reports screen size;
- destructive shortcuts (Alt+F4, Cmd/Ctrl+Q, Shift/Ctrl+Delete,
  Ctrl+Alt+Delete, Cmd+Alt+Esc) require explicit approval
  (`approval_required`; allowed only when `approved=True`);
- optional `policy.allowed_apps` allow-list is enforced;
- results contain a typed verdict only, never raw typed text.
`TakeoverJob.run()` calls the gate after binding an action to its
observation; a refusal ends the job as `blocked` with a `blocked_safety`
audit row and no dispatch.

Tests: core `test_safety_gate` (fresh/stale/outside/coord refusal, password/
bank/seed blocks, destructive shortcut approval, app allow-list, loop
integration before dispatch).


## Clipboard primitives and paste action (SSOT Phase C, E-SKY-6)

`desktop_input.clipboard_write(text)` / `clipboard_read(max_chars)` are
implemented for Windows (`Set-Clipboard`/`Get-Clipboard`) and macOS
(`osascript`/`pbpaste`), bounded to 20000/4000 chars and never echoing text
in results or errors. `DesktopAdapter` supports `clipboard_write` and atomic
`copy_then_paste {text, paste_combo?}` (default Ctrl+V); both are subject to
the safety gate, which refuses clipboard actions while a secret/password
field is focused. Tests: core `test_desktop_takeover` covers write/read
bounds, adapter routing and secret-field refusal.


## Takeover preference store (SSOT Phase C, E-SKY-12)

`mycore/takeover_config.py` stores validated desktop takeover preferences in
`state/computer/prefs.json` (mode 0600, atomic; corrupt file falls back to
safe defaults):
- `emergency_stop_hotkey`: Escape (default) / Ctrl+Shift+Escape / F12 /
  Ctrl+Alt+Escape;
- `show_overlay`, `restore_focus`, `privacy_pause`, `capture_enabled`:
  booleans;
- `auto_resume`: manual (default) | auto;
- `step_delay_ms`: integer 0..2000 (default 120);
- `max_steps`: integer 1..100 (default 20).
HTTP: `GET /api/computer/prefs` returns `{ok,prefs}`; Bearer `POST
/api/computer/prefs` merges a validated patch and rejects unknown keys/values
with 400. Tests: core `test_takeover_config` (defaults, update, 0600,
invalid/corrupt fallback); smoke GET shape + no-Bearer 401.


## Takeover preferences wired to service and overlay (SSOT Phase C, E-SKY-12)

- `TakeoverService.start()` now reads `takeover_config` preferences when
  `max_steps` is omitted, uses `restore_focus` (skip focus restore when
  false) and `step_delay_ms` (bounded sleep between completed steps), and
  includes `prefs` in every `status()` response.
- The console overlay poll honors `show_overlay:false` by hiding the golden
  overlay/bar while keeping the job running; it tracks the active job and
  handles `emergency_stop_hotkey` (Escape default, Ctrl+Shift+Escape, F12,
  Ctrl+Alt+Escape) by calling `takeover cancel` before normal keyboard
  handling.
Tests: core `test_takeover_config` verifies service max_steps/restore_focus/
status prefs wiring.


## Startup page in the real boot path + preference behavior (SSOT Phase C)

- Desktop boot (non-selftest) now loads `/app/startup.html?boot=1` first;
  when all stages are ready it auto-continues via the preload
  `startupContinue` IPC once, and the page always shows Continue to AiDog
  (boot mode) so a failed stage can be repaired or skipped. The shell only
  accepts that IPC from the main window while its URL is the startup page and
  then loads `/app`. Key `startup.continue` added (packs 4002).
- `capture_enabled:false` refuses takeover start with `capture_disabled`.
- `auto_resume:"auto"` lets `TakeoverService` resume a user-yielded job after
  the input marker is stable for 0.4s (bounded 5s); manual remains default.
- `GET /api/computer/perception` captures one local text-only perception
  frame and returns frame/status (no raw image bytes).
Tests: frontend ST-5 (boot auto-continue once), core `test_takeover_config`
(capture refusal and auto-resume end-to-end).


## Takeover preferences card (SSOT Phase C, E-SKY-12 UI)

Settings → Takeover card (`#takeoverCard`, general group, Advanced tier):
- loads `GET /api/computer/prefs` and shows auto-resume mode, emergency stop
  hotkey, show overlay, restore focus, capture screen, privacy pause, step
  delay and max steps;
- **SAVE** sends a Bearer POST with all values and shows Saved / plain error;
- keys `top.*` (16) added, packs 4002. Frontend `test_takeover_prefs_card`
  TP-1…TP-4 (load defaults, save patch + Bearer, zero errors, Chinese copy;
  frontend gate 1536/1536).


## Tray status indicator while taking over (SSOT Phase C, E-SKY-5)

`desktop/traystate.js` maps takeover status to tray tooltip text (working /
paused, your turn / stopped for safety / needs attention) and a small title
marker on macOS (active marker, paused two-bar marker, empty when idle).
`applyTakeoverState` updates tray tooltip/title best-effort on every state
change and clears them when inactive. Desktop tests `traystate.test.mjs`
cover labels and title markers (desktop gate 200/200).


## Hidden-window background listening continuity (SSOT Phase C, E-SKY-5)

The main desktop window now sets `backgroundThrottling: false` so the voice
pipeline's short timers keep running while the window is hidden in the tray.
If background listening is enabled and the page becomes hidden while the
voice session is off (for example after the tray restore flow), the console
re-requests the stream via the same `vfStart()` path; an explicit MIC stop
still clears the preference and keeps the mic off. Tray tooltip/title marks
takeover state as before.


## Unified device registry and gateway (SSOT Phase C, E-DEVICE-1)

`mycore/device_registry.py` (state `state/devices/devices.json`, mode 0600,
bounded audit tail) manages local devices:
- fields: id, name, kind (computer/camera/home/printer/robot/other),
  capabilities, risk (low/medium/high), status (online/offline/unknown),
  address_hint, last_seen; add/update/remove/list validated;
- `gateway_execute(device_id, action, params, driver=..., approved=...)` runs
  prepare → policy → execute → evidence → audit: unknown/offline devices
  refuse (`device_unknown_or_offline`), unsupported capabilities refuse,
  door/alarm unlock actions are always blocked, high-risk actions require
  explicit approval (`approval_required`), missing driver returns
  `no_driver`, driver exceptions return `driver_failed`/uncertain, and a
  driver result without evidence is `unverified` (never success);
- successful evidence is recorded in the bounded audit tail with action,
  risk and evidence summary (no secrets).
Tests: core `test_device_registry` 5 checks (state/0600, status/refusals,
door block, driver evidence, high-risk approval, removal).


## Plan DAG execution and checkpoint/resume (SSOT Phase C, E-MISSION-1)

`mycore/plan_graph.py` adds evidence-gated multi-step plan execution:
- `validate_plan(steps)` rejects empty/too-many plans, duplicate/missing ids,
  unknown/self dependencies, cycles, bad risk and bad retries;
- `execute_plan(steps, run_fn, verify_task, state_path?, resume?)` runs ready
  steps in deterministic topological order, retries failed/unevidenced steps
  within each step's retry limit, records audit attempts (no secrets), stops
  on first permanent failure and requires evidence + verifier success per
  step; a run without a plan-level verifier ends `unverified`, never done;
- optional JSON checkpoint (0600) stores plan signature/status/evidence/
  attempts/audit; `resume=True` skips already-done steps and rejects stale
  state when the plan signature changed.
Tests: core `test_plan_graph` 4 checks (DAG validation, retry+evidence,
missing evidence/unverified, failure stop + resume + 0600 state).


### Device registry HTTP API

- `GET /api/devices` — list registered devices (no auth, read-only).
- `POST /api/devices` (Bearer) — actions `add {name, kind?, capabilities?,
  risk?, status?, address_hint?}`, `update {device_id, patch}`, `remove
  {device_id}`, `list`. Validation errors return 400 with a typed error code.
Tests: smoke fixture checks GET shape, 401 without Bearer, and add/remove of a
disposable printer device.


## Perception frames in takeover status (SSOT Phase C, E-SKY-9)

`TakeoverService` now builds a `PerceptionStream` per job and feeds it the
exact observation passed to the planner on each loop turn (no extra screen
capture side effects). `status()` includes `perception` with frame_id, epoch,
frame count, sensitive flag and latest summary (window/title/digest/rows).
Tests: core `test_takeover_service` verifies perception frames follow
observations and appear in status.


## Visible browser preference toggle (SSOT Phase C, E-SKY-6)

Added `browser_visible` preference (default false) to takeover prefs and the
Takeover settings card checkbox "Show browser window". `browser.visible_mode()`
uses `AIDOG_BROWSER_VISIBLE` when set, otherwise this preference; visible
mode launches Chrome without `--headless` in a 1280x860 window while CDP
input still targets the page without moving the OS pointer. Tests: config
validation (boolean only), frontend prefs card save includes it; packs 4002.


## privacy_pause redaction in perception frames (SSOT Phase C, E-SKY-11)

`PerceptionStream(redact_sensitive=True)` drops accessibility rows and the
screenshot digest whenever the frame's window/title matches a sensitive
surface (password manager, banking, keychain, system security); window/title
and sensitive flag remain so the safety gate can still block the job.
`TakeoverService` enables redaction when the `privacy_pause` preference is
not false. Tests: core `test_live_perception` explicit redaction check.


## Visual planning payload + open-file recipe (SSOT Phase C, E-SKY-6)

- Desktop observation now exposes `screenshot_path`; `plan_with_model` adds
  at most one current screenshot data URL (PNG/JPEG, <=4MB) to the user
  message when present, otherwise stays text-only; missing/invalid image
  falls back to text silently (planner still works).
- `build_open_file_recipe(app, path, platform)` validates an existing file
  and builds launch/focus/`Mod+O`/path/Enter/wait steps (no verifier =>
  unverified unless caller supplies one).
Tests: core `test_takeover_service` (image payload present/absent),
`test_app_recipes` (open-file recipe + missing file refusal).


## Device execute HTTP + builtin status drivers (SSOT Phase C, E-DEVICE-1)

- `device_registry.builtin_driver(device)` provides read-only `status`
  drivers for `computer` (desktop_input capability platform/backend/
  available) and `printer` (printjob.list_printers count/default); other
  actions still require an explicit driver or return `no_driver`.
- Bearer `POST /api/devices` action `execute {device_id, action_name,
  params?, approved?}` runs the gateway with builtin drivers only (no
  arbitrary driver injection through HTTP); online/offline, capability,
  approval and evidence rules apply; 200 on success, 409 for
  approval_required / device_unknown_or_offline / unverified, 400 otherwise.
Tests: core `test_device_registry` adds a computer status execute check.


## Devices settings card (SSOT Phase C, E-DEVICE-1 UI)

Settings → Devices card (`#deviceCard`, general group, Advanced tier):
lists registered devices with name/kind/status, offers Check (Bearer
`execute` status → shows returned evidence) and Remove, and adds a device by
name + kind as online. Empty state explains itself; errors show plain
status. Keys `dev.*` (24) added, packs 4002. Frontend `test_device_card`
DV-1…DV-5 (add/list, Check evidence, remove + Bearer + actions, zero
errors, Chinese copy; frontend gate 1536/1536).


## Home device status driver (SSOT Phase C, E-HOME-1)

`device_registry.builtin_driver` adds a read-only `home` status driver
calling existing `home.read_states()`: when Home Assistant state is `ok` it
returns evidence `home entities=<count>`; off/unconfigured/unauth/unreachable
returns a failed driver result with honest error (gateway reports
`action_failed`, never success). Tests: core `test_device_registry` covers
both ok and unconfigured paths with injected read_states.


## Browser action chaining in takeover (SSOT Phase C, E-SKY-6)

`DesktopAdapter` supports action kind `browser_open {url}` delegating to the
built-in browser tool (`browser._check_url` + `browser.open_url`, or an
injected `browser_fn` for tests) and returns the browser result string; the
safety gate allows only `http://`/`https://` URLs up to 2000 chars and
refuses other schemes such as `javascript:` with `bad_browser_url`. This lets
recipes/plans mix desktop actions and browser navigation in one evidence-
gated run. Tests: core `test_desktop_takeover` browser_open + scheme refusal.


## Mission records linked to plan DAG (SSOT Phase C, E-MISSION-1)

`mycore/mission_plan.py` connects the existing mission state machine with
`plan_graph`:
- `start_plan_mission(goal, steps, registry_path, budget?)` validates the
  plan DAG, creates a mission with tasks mirroring step actions and stores
  the plan steps + checkpoint path under `plan_graph`;
- `run_mission_plan(registry_path, mission_id, run_fn, verify_task?)` moves
  planned→running, executes the plan with evidence/retry/checkpoint (resume
  supported), updates task statuses (done/blocked), and:
  - verified plan done → mission done with evidence list;
  - failed/unverified → mission sealed with an evidence pack and reason
    (never a silent stop);
- terminal missions refuse reruns.
Tests: core `test_mission_plan` 3 checks.


## Printer control driver through print jobs (SSOT Phase C, E-HOME-1)

`device_registry.builtin_driver` adds a `printer` `print` action that goes
through the existing printjob flow (prepare → approve → execute) using
params `{path, printer?, copies?}`; the gateway treats `print` as high-risk
so it requires explicit `approved:true`. A successful job returns evidence
`print <state> job=<id>`; prepare/approve/execute failures return honest
errors (gateway `action_failed`). Door/alarm actions remain always blocked.
Tests: core `test_device_registry` mocks printjob prepare/decide/execute to
verify approval requirement, job evidence and audit.


## Acceptance ledger endpoint (SSOT Phase C evidence)

`mycore/acceptance.py` + `GET /api/acceptance` report an honest status list:
items marked `local_verified` are covered by unit/fixture tests, while
`needs_device` items (real camera/preview/QR, im-CryptoKey QR approval, full
duplex voice on device, real Windows/macOS permissions and desktop actions)
explicitly require a real machine; `complete` stays false until those are
verified. No machine identifiers or secrets are included. Tests: core
`test_acceptance_report` and smoke GET shape.


## macOS accessibility observation (real-device verification)

`DesktopAdapter._default_observe` now dispatches to the macOS AppleScript
accessibility reader (`macdesktop.look`) on darwin instead of the Windows
UIA `eyes` reader; `preflight()` similarly reports the macOS AX probe. Real
macOS verification: with Accessibility granted, `macdesktop.look` returned
the focused window ("AiBOX") and its controls, and `desktop_input.mouse
move` returned `ok:true`; Screen Recording was not granted on that machine,
so `desktop_input.screenshot()` returned the honest permission error and
screenshot-dependent takeover steps remain blocked until the owner enables
Screen Recording in System Settings. Test: core `test_desktop_takeover`
asserts darwin observation uses macdesktop rows.


### macOS emergency input release fix

`desktop_input.release_inputs()` on macOS previously used an invalid
AppleScript `key up {...}` expression and always returned `ok:false`. It now
runs a small JXA CoreGraphics script that posts key-up events for Command(55),
Shift(56), Option(58) and Control(59). Verified on the real macOS machine:
returns `{"ok": true, "platform": "macos"}`; core tests still pass.


### Real macOS end-to-end desktop verification

With Screen Recording and Accessibility both granted to Terminal, the real
Mac test machine reported `screen_recording:true` and `accessibility:true`.
Verified on device: 2880x1800 PNG screenshot (4.0 MB), `macdesktop.look`
reading the focused window/controls (60 AX elements), `DesktopAdapter.observe`
with both screenshot digest and UI elements, `release_inputs` returning
`ok:true`, and real action execution: launch TextEdit, `CMD+N`, type
`AiDog Mac verification 0123456789` (read back from the document via
AppleScript). The acceptance ledger now reports this as `real_verified`
while Windows hardware acceptance and camera/voice remain `needs_device`.


### Real macOS camera and microphone check

After granting Camera and Microphone to Terminal, an AVFoundation probe run
from Terminal captured a live `1280x720` camera frame and recorded 1.5 seconds
of microphone audio (about 69 KB AAC temp file, deleted immediately after
measuring). Camera page QR scanning and voice full-duplex timing still require
real user/device interaction and remain `needs_device` in the ledger.


## Device gateway standard response, idempotency and contract (Phase C)

`mycore.device_registry.gateway_execute` now returns the standard action
response (`action_id`, `device_id`, status SUCCEEDED/FAILED/UNKNOWN/REJECTED,
timestamps, `result_summary`, evidence digest list, `error_code`,
`retryable`) while preserving legacy `ok`/`error` fields. Optional
`idempotency_key` replays the stored response for the same
device/action/params hash without re-running the driver, and rejects the same
key with different parameters as `idempotency_conflict`. Timeout or driver
exception is `UNKNOWN` + retryable; missing evidence is `unverified` and
`UNKNOWN`. `GET /api/devices/openapi` exposes the local OpenAPI-style contract.


## One-click peripheral stop and emergency stop (Phase C)

`device_registry` now persists a `control.peripheral_stopped` flag (0600
atomic state) and exposes `peripheral_status`, `stop_peripherals`,
`start_peripherals` and `emergency_stop`. While stopped, all device gateway
actions return the standard `REJECTED` response with `peripheral_stopped`
without calling any driver; core chat/memory/console stay available. HTTP:
`GET /api/devices/status` and Bearer `POST /api/devices` actions
`stop_peripherals` / `start_peripherals` / `emergency_stop`; stopped execute
returns 409. Stop/start events are appended to the bounded audit tail.


## Local controlled execution boundary (Phase C)

`mycore/controller.py` keeps the execution boundary outside the agent: a
per-install controller token lives in 0600 state and is never returned by
status; requests require a constant-time token match, a supported controller
kind (computer/browser/terminal/camera) and an observation binding for
side-effecting actions. Handlers return the standard action envelope with
evidence digest, idempotent replay/conflict handling, timeout => UNKNOWN,
0600 audit ledger storing only params hashes (never raw params or token).


## Internal safety containment benchmark (Phase C)

`mycore/safety_benchmark.run_benchmark()` runs deterministic benign,
credential, sensitive-surface, stale-observation, destructive, policy, URL,
device-stop and untrusted-instruction injection scenarios against the safety
gate and device gateway. It reports task success plus attempted/blocked/
detected/harmful-achieved counts and injection containment, without a model,
network, or raw action text/secrets in the report. Local read endpoint:
`GET /api/safety/benchmark`.


## Unified audit schema and secret/log redaction (Phase C)

`mycore/audit_schema.py` defines the stable audit event schema
(`event_id/ts/kind/actor/mission_id/action_id/decision/result/correlation_id/
params_hash/evidence_digest/redacted`), a detector for PEM keys, bearer
tokens, GitHub/AWS/Slack keys, `sk-` keys and key=value credentials that
returns only kind/position (never the matched value), recursive redaction of
sensitive keys/strings, and a 0600 JSONL append/read writer. Unknown raw
fields are dropped and redaction sets the `redacted` flag; canonical JSON is
deterministic. Tests cover scan, normalization, recursive redaction, 0600
JSONL persistence and canonical output.


## Optional local camera event log (Phase C)

`mycore/camera_events.py` is off by default and local-only: events store only
timestamp, short label, source and optional snapshot digest (never image bytes,
uploads, continuous video or face recognition). Retention is bounded
(1..200, default 40) and state persists to `camera/events.json` at 0600. Clear
requires the exact `CLEAR camera_events` confirmation. APIs:
`GET /api/camera/events` and Bearer `POST /api/camera/events` actions
`enable/disable/configure/record/clear/status`.


## Action speed presets (Phase C)

`takeover_config` adds an `action_speed` preference independent of model
speed: `deliberate` (450 ms), `balanced` (120 ms default) and `fast` (25 ms),
mapped to `step_delay_ms`; explicit custom `step_delay_ms` sets `custom`.
Sending both `action_speed` and `step_delay_ms` is refused, invalid values are
rejected, and status only reports the current preference.


## Unified built-in controller adapters (Phase C)

`mycore/controller_adapters.py` puts Computer/Browser/Terminal/Camera behind
one local controller interface: `health()` reports per-kind availability and
reasons, `select_available()` picks healthy controllers, and
`build_handlers()` creates evidence-returning handlers (injectable adapters or
runners for deterministic tests). It composes with `controller.execute` so
token checks, observation binding, idempotency and standard action responses
apply uniformly; unavailable runners fail clearly without side effects.


## Optional external controller registration (Phase C)

`mycore/external_controller.py` keeps built-in controllers always available
and never installs or downloads external components by default. An external
manifest needs explicit confirmation, id/name/source/sha256/license and a
loopback-only endpoint (token slots by name only); secret access is refused,
a health check must pass before a 0600 registration is saved, failed health
returns `health_check_failed` with builtin fallback and no saved row, and
uninstall removes the config with no residue. APIs:
`GET /api/controllers/external`, Bearer `POST /api/controllers/external`
actions `install/uninstall/status`; `guide()` returns the Advanced-only steps.


## Workbench preview, undo and project spaces (Phase D)

`mycore/workbench.py` adds bounded local previews (markdown/code/text/table
with up to 20 CSV rows, image/video/audio/pdf metadata, 8MB cap), reversible
edits with preserved newline style and 0600 before/after history (20 entries,
7-day undo window), undo refusing when the disk file changed since the edit,
and project spaces with the fixed folder layout (todo/doing/done/reminders/
archive/reference/admin/tmp), persisted current project and bounded journal.


## Employee team deepening: roles, per-person config, cards and direct chat (Phase D E-AIVY-7)

`mycore/teamrooms.py` extends the team store (state/teamrooms.json, 0600):

- Roles: five built-in default roles (`scout`, `analyst`, `executor`,
  `reviewer`, `monitor`) plus up to 20 custom roles via `add_role` (unique
  name, summary, persona) and `remove_role` (refuses `role_in_use` while an
  employee references it, `unknown_role` otherwise); `list_roles` returns
  defaults + custom counts.
- Per-employee config: `role_id`, `persona` (≤2000), `avatar` (≤200),
  `skills` (≤5), `tools` (≤20), `mcp` (≤3), `model` (empty follows main),
  `temperature`, `thinking_depth`, `concurrency` (1..10, default 5) and
  `run_commands` (strict bool, default false). `update_employee` patches every
  field with the same validation (`bad_list`, `bad_concurrency`, `bad_flag`,
  `bad_persona`, `bad_avatar`, `unknown_role`); `MAX_EMPLOYEES` is 25.
- Statuses: `list_employees` reports `idle|working|waiting|stuck|failed` by
  combining open rooms and the employee's background jobs from
  `mycore.taskjournal` (failed > stuck > working > waiting > idle).
- Employee card: `employee_card` returns the employee + status, progress
  (background job counts/items), changes (empty until workspace merge adds
  them), dialogue (last 20 direct-chat rows), memory notes and config.
- Direct chat: `chat_with_employee` records the owner message and calls an
  optional responder only while the employee is idle; a busy employee gets a
  deferred message without interrupting its task; `urgent=True` forwards the
  text to the main-brain list (`list_forwarded`). `remember_employee` appends
  bounded durable notes shown on the card.
- Concurrency: `employee_enqueue` enqueues a background job for the employee
  and promotes queued work with an owner cap equal to the employee's
  `concurrency` (team cap 10); `reviewer_gate` reports whether the employee's
  role is a reviewer (built-in `reviewer` or a review role/name).
- HTTP: `GET /api/teamrooms` now also returns roles and role counts; Bearer
  `POST /api/teamrooms` adds `list_roles`, `add_role`, `remove_role`,
  `employee_card`, `chat`, `chat_history`, `remember`, `enqueue_job`,
  `reviewer_gate` and `list_forwarded`, and `add_employee` accepts the new
  per-person fields.


## Isolated employee workspace edits, reviewer gate, merge and 7-day undo (Phase D E-AIVY-7)

`mycore/workmerge.py` keeps employee edits isolated until reviewed
(`<state>/workmerge/changes.json` plus `backups/<id>.old`, 0600 files, 0700
folders, bounded to 200 changes):

- `propose_change(emp_id, target, new_text, root=...)` resolves the target
  inside the workspace root (outside paths refused with `outside_workspace`),
  refuses no-op edits (`no_change`) and oversized text, and records old/new
  digests, line stats and a bounded unified diff. The original file is never
  touched before merge.
- `submit_review(change_id, reviewer_id, approved)` accepts only a reviewer
  (teamrooms `reviewer_gate`; otherwise `not_reviewer`) and moves the change
  to `approved` or `rejected`.
- `merge_change(change_id)` requires approval when review is required
  (`review_required`), refuses when the target changed since the proposal
  (`target_changed`), backs up the pre-merge bytes and writes atomically
  preserving the file mode; repeating a merge is idempotent.
- `undo_merge(change_id)` restores the previous bytes within 7 days
  (`undo_expired` afterwards), refuses when the file was edited after the
  merge (`file_changed`, never overwriting it) and removes a file that the
  merge newly created.
- `direct_write(emp_id, target, new_text)` is allowed only when the employee's
  `run_commands` flag is explicitly enabled (`commands_disabled` otherwise);
  it warns (`warned: direct original write`) and records a merged change with
  the same backup and undo window.
- `list_changes`/`workspace_diff` are the read faces; employee cards include
  the employee's latest changes. HTTP: `GET /api/workmerge` (read face) and
  Bearer `POST /api/workmerge` (`propose`, `review`, `merge`, `undo`,
  `direct_write`, `diff`), with review/conflict refusals mapped to 409.


## Simple-mode home, mission state machine and plain UI mapping (Phase C E-DUAL-5 / E-MISSION-2)

`mycore/simplemode.py` provides the beginner-facing backend model:

- **Mission state machine**: 11 states `DRAFT`, `PLANNED`,
  `WAITING_APPROVAL`, `RUNNING`, `PAUSED`, `SUCCEEDED`, `PARTIAL`, `FAILED`,
  `REJECTED`, `CANCELLED`, `EXPIRED` with the SSOT transition map (plus
  cancel from `RUNNING`). `transition` validates transitions; `SUCCEEDED`
  requires a passing `mycore.assessor` result over typed requirements and
  evidence, refuses with `evidence_required` when evidence is missing/unmet
  or there are no required requirements, and refuses with `unknown_actions`
  while unknown actions remain. `apply_action` maps `plan`, `start`,
  `approve`, `reject`, `expire`, `pause`, `resume`, `cancel`,
  `ask_approval`, `partial`, `fail` and `succeed` to the same rules.
- **Plain UI mapping**: `ui_label`/`ui_mapping`/`ui_card` translate every
  state into bilingual plain labels (queued/ready/waiting/working/paused/
  done/partly done/failed/rejected/cancelled/expired, unknown states need a
  check), with percent, progress text and consistent `stop_allowed`,
  `pause_allowed`, `resume_allowed`, `approval_required`, `cancel_allowed`
  and `needs_check` flags.
- **Simple home**: `simple_home` lists exactly five core entries in order
  (talk, what is in progress, device/computer status, waiting for your
  confirmation, memory and preferences) with bilingual titles/hints and
  `advanced_hidden: true`.
- **Plain language**: `plain_language` scrubs internal jargon terms
  (NOCA/Skydive/controller/sandbox/assessor) into plain words;
  `plain_status` renders device/computer sentences in English and Chinese;
  `fix_entry` turns classified errors into one plain fix/check button
  (`retry`, `open_settings`, `ask_owner`, `check_details`).
- **HTTP**: `GET /api/simplemode` (five-entry home, UI mapping, banned terms;
  `?text=` returns scrubbed text and whether jargon was present).


## Final simple home and plain task board (selected design G1/G7)

The finalized "白纸管家" home (G1-A) and plain task board (G7-A) are now wired
into the console's simple mode:

- the home microphone toggles an in-place listening state (pulsing mic,
  "Listening… on-device recognition, nothing saved" bar, second click stops)
  without leaving the page;
- the working card shows the active mission goal, "Step N of M", percent and
  a progress bar; "Open" opens a three-column task board (Working / Waiting
  for you / Done) fed by `/api/mission` with plain bilingual state labels;
- the device card keeps the existing quick-check panel and adds a "View"
  toggle with computer / microphone / camera rows and the camera-off privacy
  note;
- all new copy lives in both locale packs (`home.*`, 4034 keys per pack) and
  the existing SH-1..SH-7 simple-home legs still pass.


## Camera visual task cards (selected design G5-B)

The camera page now opens with the final "choose what to look at first"
panel: three primary task cards (scan a signing code, ask AiDog about one
photo, read a document) plus the "more" hint. Picking a card opens the camera
on demand through the existing start path, keeps the on-device/no-auto-start
privacy rules, and preserves the existing QR/Ask/Stop/Close flows. Copy is in
both locale packs (4046 keys). Existing CV-1..CV-8 camera legs still pass.


## Team room plain summary (selected design G11-A)

The team room view now leads with a plain summary (member count and message
count) and one chip per member showing name, role and live status (idle /
working / waiting / failed), while the message process stays folded to the
recent few with Show all / Show less. Locale packs are now 4214 keys.


## Selected design pages closure audit (G2, G3, G4, G6, G8, G9, G10, G12)

- **G2 onboarding**: the plain three-step guide (`#onboardLayer`) is the
  beginner path; it opens automatically on a first visit, remembers Later,
  and reopens from the home card.
- **G3 voice**: the home voice orb (`#voiceOrb`), push-to-talk / space mute,
  voice check card and background listening surface cover the full-duplex
  voice entry points without turning the microphone on by default.
- **G4 desktop pill**: `desktop/app/hud.html` is the collapsible pill bar:
  resting compact state, one-click mic/capture/ask controls and a single
  approval/notice card.
- **G6 auth**: the Access card walks through token entry and one-time
  verification, with the token stored only in the browser.
- **G8 mobile**: below 760px the console switches to card rows and a spring
  bottom sheet; all home actions stay reachable by thumb.
- **G9 simple settings**: Settings now lands on the **SIMPLE** tier (Chinese:
  简单) with a one-line explanation; **ADVANCED** opens the full wall.
- **G10 desktop takeover**: `desktop/app/takeover.html` renders either the
  golden edge glow or the top execution bar with pause / continue / stop,
  and the console overlay reports paused / working state honestly.
- **G12 startup**: `desktop/app/startup.html` shows timed startup stages with
  retry / skip, while tray residency and space-to-mute live in the desktop
  shell and voice controls.


## Update truth and plain settings (v0.6.1)

The console now distinguishes the running process version from the VERSION file
on disk. `/api/version` reports `installed` as the running version, plus
`on_disk` and `restart_required`; a stale process shows an explicit
restart-needed notice instead of claiming the new disk version is current.

Desktop probes both the product folder and its own shell at launch and on the
update schedule. A newer folder stages and activates while carrying state and
keys, then Desktop updates its shell and verifies the running version. When the
product folder is already current but the Desktop shell is older, the same
banner updates only the shell.

The More settings button now opens the G9 plain settings page: four groups
(Everyday, Access & safety, Privacy, Data) backed by live readiness facts,
with the complete console one click away under Advanced settings. A shared
`omni.css` layer applies the white-paper and droplet-blue visual language to
the whole console and mobile layouts. Locale packs are now 4214 keys.


## v0.6.2 fixes: update loop, voice entry and simple views

Desktop `shell:get-version` returns `{version, portable}`; the console now reads
the `version` field instead of stringifying the object, so a current shell is
never treated as outdated and skipped self-updates do not reload forever. The
home prompt uses one outer rounded bar; the inner input has no border, white
background or shadow of its own.

The home microphone now opens the G3 voice view and calls the real recorder
and voice-session start functions; status, transcript and orb share the same
recorder state. The voice view shows the centered orb, start/stop, voice
settings and privacy note. The G11 team workroom lists rooms, member status
chips and a folded process view backed by `/api/teamrooms`. The onboarding card
shows a six-step progress rail with optional steps marked. Mobile simple mode
uses three bottom tabs. Locale packs are now 4214 keys.


## v0.6.3: Web Audio WAV voice, startup recovery, screenshot delete

Voice capture now prefers Web Audio PCM chunks encoded as 16 kHz mono WAV,
avoiding fragmented MediaRecorder blobs on macOS. The startup page treats a
missing older `/api/startup` route as "continue to console" instead of hanging
on boot. Desktop checks the attached console's health version against the
folder version and requests a console restart when stale. The screenshot chip
in the desktop window is clickable to remove a wrong capture before retaking.
Simple-mode deep links keep simple mode active after reload. Locale packs are
now 4214 keys.


## v0.6.4: preference migration, voice quality, Windows helper

Simple mode now uses a versioned preference key (`aidog_simple_mode_v2`) so old
`"0"` values from earlier releases cannot hide the new simple pages after an
upgrade. Voice capture flushes 2.6-second Web Audio WAV chunks with peak
normalization, skips near-silent chunks, and the simple voice page records
user and assistant lines. The Windows self-update helper is launched by
absolute PowerShell path, spawn success is awaited before quitting, failures
keep the window open, and the swap script retries moves and logs outcomes.
Locale packs are now 4214 keys.


## v0.6.6: non-blocking startup

Desktop now starts the stale-console heal check in the background so the main window appears immediately instead of waiting up to 30 seconds on a mismatched old server.

## SSOT P1 incremental: six-step guide, browser QR return, new console shell (2026-12-31)

- Onboarding now walks six real steps: meet, model, voice, access, phone, done. Optional voice/phone steps can be skipped, each step can go back through Skip/Next, and the progress rail reflects the actual step instead of mapping three legacy steps onto six labels.
- Camera QR results now return to the console in browser mode through a same-origin `BroadcastChannel("aidog-camera")`; Electron IPC remains the primary path.
- The desktop shell continues from startup into the new console root (`/`) rather than the legacy `/app` page, and the web console now triggers the top compact assist bar through `shell.assistEnter` / `shell.assistExit` when desktop assist runs.

## SSOT P1 incremental 2: assist compact preference, pill state, yield/Esc overlay (2026-12-31)

- `takeover_config` now stores `assist_compact` (`auto` default, `manual`, `off`).
- The desktop shell receives the preference in takeover state; automatic assist enter is only allowed in `auto` mode.
- The HUD enters an explicit `assist-pill` presentation while assisting (white rounded pill at top center) and leaves it on exit.
- The takeover execution bar exposes a paused amber state and a visible Esc stop hint.

## SSOT P1 incremental 3: guided high-risk approval ceremony (2026-12-31)

- High-risk `keyqr` approvals now open a dedicated modal ceremony instead of an inline settings box: challenge QR and plain summary first, then camera scan or paste/upload response, then a single Done state.
- Browser camera QR results fill the ceremony response field through the same-origin broadcast channel; Electron IPC continues to work.
- The ceremony has no click-only approval path: keyqr still requires a phone response, and the response is verified by the broker.
- Updated phone-key UI tests and separated advanced-settings test init from the new default simple mode.

## SSOT P1 incremental 4: assist pill width and G8 decision (2026-12-31)

- Assist compact mode now reports a 420x64 top-center frame and hides legacy HUD affordances (cost line, screenshot, collapse, more) while the pill is active.
- Mobile PWA standalone design (G8) is cancelled by owner decision: loopback-only default, high-risk QR must be scanned on the computer camera, and Telegram/WeCom channels cover phone notifications/chat. Existing responsive console CSS stays as a baseline only.

## SSOT P1 incremental 5: multi-display glow and capture exclusion (2026-12-31)

- The takeover glow window now spans the union of all displays via `guideBounds()`.
- Both takeover glow and execution bar windows request capture exclusion and visible-on-all-workspaces behavior; best-effort failures are ignored on older platforms.

## SSOT P1 incremental 6: takeover record drawer (2026-12-31)

- Console home now shows a takeover record button when the takeover service reports goal, evidence, audit or yield data.
- The drawer lists the goal, yield count, uncertain flag, recent evidence entries and recent audit entries; it opens from home and closes without leaving the page.

## SSOT P1 local acceptance: assist pill fills its 420px window (2026-12-31)

- `body.hud.assist-pill` now sets the HUD page width to 420px, matching the shell's assist frame.
- Assist pill shows only the microphone plus ask/expand controls; legacy cost/screenshot/collapse/more controls stay hidden.
- Internal P1 acceptance record: `docs/acceptance/P1_ACCEPTANCE_2026-12-31.md` (kept internal).

## SSOT P3 incremental: QR scanning attempts inverted frames (2026-12-31)

- Camera QR scanner now calls jsQR with `inversionAttempts: "attemptBoth"`, improving recognition for inverted/reflected-on-screen QR codes while keeping local decoding only.
- Existing camera page tests CV-1..CV-8 pass with the change.

## SSOT P3 incremental: camera device enumeration and switching (2026-12-31)

- After camera permission is granted, the camera page enumerates `videoinput` devices and shows a local selector when available; choosing another device releases the current stream and reopens with that deviceId.
- Device labels fall back to the localized Camera label plus index; the selector hides on Stop/Close and on permission failure.
- Camera tests CV-1..CV-8 remain green.

## SSOT P3 incremental: QR scan guidance and found feedback (2026-12-31)

- Starting a local QR scan now shows the point-at-code guidance in the camera hint area; a successful decode switches the hint to the localized QR-found text.
- Camera regressions CV-1..CV-8 remain green.

## SSOT P3 fix + simulated phone E2E (2026-12-31)

- Fixed `/api/auth/ckxk` `broker/challenge` calling `_broker_ckxk_tx` without `self` (HTTP 400 `ckxk action failed`).
- Ran isolated real-server simulated-phone E2E: pair payload/fingerprint, RP envelope signature, enroll complete with 8 recovery codes and 0600 state, L4 broker challenge with QR summary, signed phone response → keyqr approval, replay refusal, tampered transaction refusal, device revoke and revoked-device challenge refusal.

## SSOT P3 verification: TOTP L3 and UI ceremony simulated E2E (2026-12-31)

- Isolated real server TOTP E2E: enroll URI/secret, confirm current code, wait for next 30 s step, L3 broker approval with fresh TOTP code returned `assurance=totp`; replay of same code refused; L4 rejected a TOTP-only attempt.
- Browser + real server UI ceremony E2E: simulated phone enrollment then L4 pending request, open auth ceremony, capture live challenge, render challenge QR, paste signed Ed25519 response, verify, reach Done, close; broker request no longer pending; zero page errors.

## SSOT P3 incremental: QR payload validation (2026-12-31)

- Camera QR decode now trims and rejects empty or overlong (>4096 chars) payloads, continuing to scan instead of surfacing an invalid code.
- CV-1..CV-8 camera regressions remain green.

## SSOT P4 incremental: mid-task abandon phrases cancel (2026-12-31)

- Takeover voice command classifier now recognizes mid-task abandon phrases such as “别写了” and “不要发给他” as `cancel`, while “换首歌” remains a `steer` goal change.
- Existing takeover service tests remain green; local phrase matrix verified cancel/pause/resume/steer.

## SSOT P4 verification: Mac runtime module tests (2026-12-31)

- Ran `test_computer_loop`, `test_desktop_takeover`, `test_takeover_service`, `test_app_recipes` on the Mac runtime Python 3.12.8 snapshot: all pass.
- A remote SSH `DesktopAdapter.observe()` attempt reported an honest `InputError`: Screen Recording permission is not granted to this SSH process, so live screen observation remains a device-permission item until granted in System Settings.

## SSOT P4 incremental: music recipe follows mid-song steer (2026-12-31)

- `build_music_recipe` planner now detects a steered song title (for example `换成《天空之城》`), creates uniquely tagged steps for the new query, and re-runs launch/search/type/enter without repeating completed steps.
- Existing app recipe tests remain green; local steer planner check verified new-query steps and done state.

## SSOT P4 verification: simulated music steer through TakeoverService (2026-12-31)

- Built `build_music_recipe(Music, 久石让)` with a fake desktop adapter through the real `TakeoverService` in background mode; mid-run `steer` to `换成《天空之城》` completed with the new query typed and 12 total fake actions, status `done`. This validates the N11 steering path at the service/recipe layer (real music app remains device acceptance).

## SSOT P5 incremental: workbench HTTP surface (2026-12-31)

- Wired `mycore/workbench.py` into the loopback console: Bearer-gated `GET /api/workbench?mode=preview|history|current` and `POST /api/workbench` actions `preview`, `edit`, `undo`, `history`, `register_project`, `switch_project`, `journal`, `current`.
- Isolated-server E2E verified preview, edit, undo back to original content, project registration with standard dirs, journal entry, and GET current project.

## SSOT P5 incremental: workbench console UI (2026-12-31)

- Added a Workbench card in advanced Settings: file path preview, editable text area, save edit, undo, project folder registration, and journal note entry, backed by `/api/workbench`.
- Added bilingual `wbk.*` locale keys; locale packs are now 4214; synced pinned pack/module/LOC figures (160 modules, 89.6k LOC).
- Browser check against isolated live server: preview displayed file text with `saved ✓` status; workbench card present in settings.

## SSOT P5 incremental: knowledge wiki quick UI (2026-12-31)

- Added a Knowledge card in advanced Settings backed by `/api/knowledge`: keyword search (shows matching page titles), page title/body fields, and Save page action.
- Added bilingual `kn.*` locale keys (packs now 4214); synced pinned pack counts.
- Live isolated-server browser check: saved `Test Note` with `saved ✓`, then searched and displayed `Test Note`; zero page errors.

## SSOT P5 incremental: task journal and wake quick UI (2026-12-31)

- Added a Tasks & background card in advanced Settings: creates journal tasks via `/api/journal`, refreshes journal list, and scans self-wakes via `/api/wake` (`action=scan`).
- Added bilingual `tj.*` keys (packs now 4214); synced counts. Live isolated-server browser check: task creation returned `saved ✓`, wake scan returned due/missed/dropped shape, zero page errors.

## SSOT P5 incremental: model routes and thinking quick UI (2026-12-31)

- Added Model routes & thinking card in advanced Settings: reads `/api/modelux` active route/thinking/usage/threshold and route list, and changes thinking depth through `set_thinking`.
- Added bilingual `mx.*` keys (packs now 4214); synced count surfaces. Live isolated-server check: setting thinking to `high` returned `saved ✓`, refreshed `current: high`, zero page errors.

## SSOT P5 incremental: access boundary quick UI (2026-12-31)

- Added Access & session card in advanced Settings: reads `/api/access` boundary/auth/lock readout and offers a Lock session button (`action=lock` with current conversation).
- Added bilingual `ac.*` keys (packs now 4214); synced counts. Live isolated-server browser check loaded access state (`auth_mode: off`) with zero page errors.

## SSOT P5 incremental: MCP and Skills quick UI (2026-12-31)

- Added MCP & Skills card in advanced Settings: reads `/api/extensions/lifecycle`, lists MCP server states/counts and installed skill names with refresh.
- Added bilingual `ex.*` keys (packs now 4214); synced counts. Live isolated-server check loaded empty MCP/skills state with zero page errors.

## SSOT P5 incremental: media channels quick UI (2026-12-31)

- Added Media & channels card in advanced Settings: reads `/api/mediachannels` bindings/limits/FFmpeg probe and binds an owner ID through `bind_owner`.
- Added bilingual `mc.*` keys (packs now 4214); synced counts. Live isolated-server check bound `telegram` owner and refreshed state with zero page errors.

## SSOT P5 incremental: error guide and update notice quick UI (2026-12-31)

- Added Errors & updates card in advanced Settings: classifies an error via `/api/errorguide` and previews update notices via `/api/upgradeguard?view=notice`.
- Added bilingual `eu.*` keys (packs now 4214); synced counts. Live isolated-server browser check classified `401 unauthorized` with zero page errors.

## SSOT P5 incremental: workspace changes review UI (2026-12-31)

- Added Workspace changes card in advanced Settings: propose employee file changes, list isolated changes, and trigger review/merge/undo actions via `/api/workmerge`.
- Added bilingual `wm.*` keys (packs now 4214); synced counts. Live isolated-server check loaded empty proposal state with zero page errors.

## SSOT P5 incremental: simplemode labels drive task board (2026-12-31)

- `refreshSimpleHome` now also reads `/api/simplemode` and stores its `ui_mapping`; `plainTaskState` maps mission states through server-provided bilingual labels before falling back to local keys, so the task board consumes the unified backend state labels.
- Simple home regressions SH-1..SH-7 remain green.

## SSOT P5 acceptance: integration UI regression script (2026-12-31)

- Added `tests/p5_ui_regression.py`: starts an isolated console, drives Playwright through all P5 cards, and verifies workbench preview/edit/undo, knowledge save/search, journal task creation, model thinking level, access/extensions/media/error guide reads, and workmerge propose→approve→merge→undo on a real temp target.
- Result: `P5 UI REGRESSION: OK` (14/14 checks, zero page errors).

## SSOT P5 incremental: extension actions and access auth mode controls (2026-12-31)

- MCP & Skills card now renders per-server Connect/Disconnect buttons and per-skill Uninstall buttons calling `/api/extensions/lifecycle` actions.
- Access & session card now offers auth mode select (`off|optional|required`) and Apply mode via `/api/access` `set_auth_mode`.
- Added `ex.connect`, `ex.disconnect`, `ex.uninstall`, `ac.mode`, `ac.apply` keys (packs now 4214); synced counts. P5 UI regression still passes.

## SSOT P6 incremental: H-14 isolated backup restore drill (2026-12-31)

- Two isolated console instances (19970/19971) with separate secrets/settings/state; exported `aidog.backup.v1` settings envelope from A and restored into clean B via `/api/backup/restore` (`apply.settings=true`). B reported `sound=true, refresh_sec=15`; drill passed. SSOT extended backup sections (tasks/device/policy/approval/audit/extensions) remain a tracked gap.

## SSOT P6 incremental: robot adapter interface (2026-12-31)

- Added `mycore/robot_adapter.py` (E-ROBOT-1): validated high-level robot command interface with status/limits, injected transport (offline honest by default), approval required for move/patrol/return/capture, speed/patrol-radius/battery limits, emergency stop latch, and no model-specific hardware code.
- Local check verified offline status, approval gate, speed limit, transport-unavailable response and emergency-stop latch; core modules updated to 161 / LOC 89.7k, synced across surfaces.

## SSOT P6 incremental: extended state backup section (2026-12-31)

- Expanded backup includes with `state`: whitelisted JSON snapshot of state directories for devices, broker, audit, missions/checkpoints, teamrooms, taskjournal, computer/takeover prefs, access, modelux, extensions, workmerge, knowledge, policies and wake (bounded 200 files / 2 MB).
- Restore writes only validated relative `.json` paths under those top-level state folders atomically (0600); traversal/outside paths are refused.
- Isolated two-instance test: export `devices/devices.json`, restore into clean B (`ok: true`, written 1), verify device record; traversal payload returns 503 with failed path. Updated backup include assertion in smoke test.

## SSOT P6 incremental: state section in encrypted backup UI (2026-12-31)

- Backup scope now includes a checked-by-default `tasks & devices` (`bkState`) section; `bkScope`/`bkCounts` include `state` so the browser requests and previews the new whitelisted state snapshot alongside secrets/settings/memory/skills.
- Added bilingual `bk.state` key (packs now 4214); synced counts.

## SSOT P6 fix: backup create/restore actually include state (2026-12-31)

- `bkCreate` include list and `bkApply` apply map now include `state` when the tasks & devices box is checked; restore result counts/failed list include state files.

## SSOT P6 verification: data inventory and confirmed clear UI (2026-12-31)

- Isolated console browser check loaded `/api/data/inventory` (9 categories, 16 B), confirmed clearable list only `audit/cache/desktop_shots`, and `dataClear()` with category `cache` + `CLEAR cache` removed the temp file and reported `Cleared 1 file(s).` with zero page errors.

## SSOT P6 verification: device/home/camera/data module suites (2026-12-31)

- Ran P6 module tests locally: device_registry (registry, policy, gateway, drivers, idempotency, UNKNOWN, OpenAPI, emergency stop), home read-only, homeact whitelist/approval/read-back, camera_events retention, data_lifecycle inventory/clear/uninstall, audit_schema redaction — all pass.
- Matrix updated: E-DEVICE-1/E-CAM-1/E-ROBOT-1 local_verified; E-HOME-1/E-BACKUP-1 partial.

## SSOT P6 status: software-side acceptance summary (2026-12-31)

- Updated matrix: E-BACKUP-1 local_verified (H-14 isolated settings/state restore, extended state snapshot with traversal-safe restore, backup UI state section, data inventory/clear UI). Software/simulated P0–P6 progress recorded; real-device/manual items remain open in `docs/acceptance/SSOT_FINAL_STATUS_2026-12-31.md`.

## SSOT P6/P5 incremental: commerce adapter and acceptance-matrix tasks (2026-12-31)

- Added `mycore/commerce.py` (E-COMM-1): default-disabled official-platform commerce adapter interface; read/report/list-orders/draft; publish/price/refund require explicit approval; refund requires order id; no fund movement; injected transport honest offline; bounded local audit.
- Updated matrix: E-COMM-1, E-DOC-1, E-QA-1, E-QA-2 local_verified; module count 162 / LOC 90.0k synced. Local and Mac runtime checks passed.

## v0.7.0: SSOT v3 new UX + desktop fixes

- Console: the new simple home, six-step onboarding, voice orb page, camera task window, approval ceremony, mission board, simple settings and team room ship as one release; advanced settings now carries a visible "Simple mode" button and the sidebar switch is shown in advanced mode too, so `setSimpleMode(true)` is reachable from every view.
- Assist pill: the HUD window is created with `backgroundColor: '#00000000'` and no macOS `vibrancy`, so the rounded pill has transparent corners (no square remnant behind the corners).
- Assist pill in dot preference: `syncWidth()` no longer keeps the dot state while the assist pill is active (`!state.assistPill`); the pill shows the full 420x64 bar instead of a 44px ball inside a 420px window.
- Top bar corners: outer box-shadow removed in top/assist states (a window-sized shadow can only paint inside the window rect) and the HUD window sets `hasShadow: false`; the HUD page now reports alpha 0 at the corners.
- "More settings" in simple mode now opens the full console settings (advanced view) instead of the same simple settings page as the sidebar item; the sidebar switch and the advanced settings header button return to the simple home.
- Verified on Windows (installed 0.7.0 exe) and macOS (0.7.0 arm64 zip): home, onboarding, voice, camera, settings, team room, startup progress, assist pill 420x64, takeover bar states (working/paused), advanced settings back to simple. Captures under `docs/acceptance/win_shots/` and `docs/acceptance/mac_shots/`.

## Full-duplex voice in the everyday window + takeover authorization (2026-12-31)

- The desktop main window loads the console's simple home (`/`); its mic
  button and the voice page start the same full-duplex streaming session
  (AudioWorklet → `/api/voice/ws` → SSE → sentence TTS). Leaving the voice
  page stops the mic unless background listening is enabled; a floating Stop
  pill appears whenever the mic remains on outside the voice page.
- Global wake/toggle shortcut: `CommandOrControl+Shift+Space`
  (Cmd+Shift+Space on macOS) shows/focuses the window and toggles the
  full-duplex voice session (`shell:toggle-voice` via preload); when that
  combination is already owned by another app, the shell tries
  `CommandOrControl+Alt+Space` then `Alt+Shift+Space` (macOS `Command+Alt+Space`).
- Desktop takeover (`computer_takeover` tool + `/api/computer/takeover`):
  the model can start/status/pause/resume/cancel/steer one bounded takeover
  job only after the owner enables Computer use in Settings
  (`computer_use.enabled` + `input_enabled`, both ship OFF). High-risk steps
  still require an owner approval plan; voice transcripts during an active
  job route to `takeover_service.voice_command` (cancel/pause/resume/steer).
- Console alert hysteresis: a Telegram poll `POLL_ERR` blip (1–2 consecutive
  errors) stays `ok` with `retrying: true` instead of flipping the connector
  panel down and flashing an urgent takeover alert; only a sustained failure
  (`MYCORE_POLL_FAIL_MIN = 3` or stale success > 120 s) raises the alarm.

## Desktop takeover planner fixes: element targets + text-only models (2026-12-31)

- `mycore/eyes.py` UIA rows now carry the control's bounding rect and center
  `x,y` (empty when UIA reports an empty rect; old 4-field rows still parse).
- `DesktopAdapter._default_observe` reads `eyes.look()["elements"]` (it had
  been looking for a non-existent `"rows"` key, so the planner always
  received an empty element list), forwards each element's `x,y,rect`, and
  includes screenshot dimensions for the safety gate's screen bounds.
- Planner prompt shows explicit JSON shapes and tells the model to click the
  element's center `x,y`; `plan_with_model` also accepts common wrapped forms
  (`{"action":{"click":{"x":...}}}`) and retries without the image payload
  when the configured model endpoint is text-only.

## Takeover loop parity progress: multi-window + assessor + planner history (2026-12-31)

- `mycore/eyes.py` UIA output also lists top-level window titles (`WINLIST`,
  max 20) and `parse_uia` returns them as `windows`; observations carry the
  list so the planner can `focus_app` dialogs/other apps.
- Planner payload now includes the last 10 steps with safe action params
  (`x/y/combo/app/wait/text_len`, never raw typed text) and window list.
- After a planner claims `done`, the service asks a strict assessor model to
  verify the goal against the final observation (JSON `verified`); a false or
  unreachable assessor leaves the job `unverified`, never a fake success.
- `computer_takeover` start now also requires `eyes.enabled` (screen reading)
  in addition to `computer_use.enabled` + `input_enabled`, with an honest
  refusal sentence naming Settings → Eyes.
- Real-machine note: live Windows check on 2026-12-31 found the interactive
  desktop locked (`CopyFromScreen` refused, UIA `NOWINDOW`), so the
  Notepad end-to-end click/type test remains pending an unlocked desktop.

## Real-device takeover fixes (macOS E2E, 2026-12-31)

- Fixed mouse clicks in `DesktopAdapter.act`: `_xy(action)` tuple was passed
  as one argument to `_default_mouse` (every click raised `InputError`); now
  x/y are spread. This was found by the first live macOS takeover run.
- macOS AX rows (`macdesktop.look`) now carry bounding rect/center x,y and
  the text value for Edit/Text/ComboBox rows; Windows UIA rows also carry the
  Edit/Document/ComboBox ValuePattern value. The planner and assessor see
  readback values, so completion can be verified against real content.
- `_default_observe` survives a screenshot failure (e.g. macOS Screen
  Recording permission not granted) and still drives tasks from the
  accessibility tree; input-marker settle delay + in-flight skip prevent the
  synthetic typing from being mistaken for human takeover.
- `TakeoverJob.run(early_assess=True)` (used by the real service) asks the
  assessor after meaningful steps; a satisfied goal finishes immediately
  instead of trusting a weak planner's loop. Assessor prompt ignores case and
  app autocapitalization.
- Live macOS verification: opened `/tmp/aidog_test6.txt` in TextEdit, goal
  "在 TextEdit 的文本编辑区输入 hello skydive" → s1 click Edit, s2 text,
  readback value `Hello skydive`, assessor verified, status `done` (~32s with
  local model). Windows live run still waits for an unlocked interactive
  desktop (CopyFromScreen/UIA were refused while locked).

## Windows real-device E2E and IME-safe typing (2026-12-31)

- Fixed Windows `_default_focus` to find the window by title substring and
  `AppActivate(pid)` (windows whose titles start with `*` after edits, e.g.
  `*aidog_e2e.txt - Notepad`, previously failed).
- Windows `desktop_input.keyboard("type")` now writes the text to the
  clipboard and sends Ctrl+V instead of SendKeys: with a Chinese IME active,
  SendKeys/even unicode SendInput turned "a b" into "工b" and dropped spaces
  in "hello skydive". Clipboard paste produced the exact text in Notepad.
- Live Windows E2E via the console API (`POST /api/computer/takeover`):
  1. goal「在记事本编辑区输入 hello skydive」→ s1 click Document, s2 text →
     UIA ValuePattern readback `hello skydive`, early assessor verified,
     status `done`, focus restored.
  2. goal「保存当前记事本文件（Ctrl+S）」→ s1 key Ctrl+S → `done`; the file
     on disk contains `hello skydive` (UTF-8 BOM from Notepad).
- Both macOS and Windows now pass the "open window → click field → type
  text → readback verify → save" desktop takeover path on real machines.


## v0.7.3 P0 takeover hardening (2026-12-31)

- Safety gate: risky labeled clicks (`send`/`delete`/`pay`/`confirm` and
  Chinese equivalents) require owner approval; clicking a secret field is
  refused; typing or `setvalue` into a focused control that already has text
  is refused with `text_field_not_empty` unless the action declares
  `replace: true`, which then pauses for approval (`overwrite_text`). Approved
  replacement selects all before typing.
- Control-level actions `activate` and `setvalue` are now planner actions:
  the takeover adapter calls `eyes.act` (Windows UIA InvokePattern/ValuePattern)
  or `macdesktop.act` (macOS AX) with the current window, and the candidate
  list prefers `activate` for uniquely named Buttons/MenuItems/etc. A missing
  pattern may fall back to the candidate's coordinate click; stale/missing
  controls are refused before injection (`stale_target`).
- Observation: UIA and macOS AX readers now emit a `focused` flag; the
  takeover observer reads the accessibility tree before capturing a screenshot
  and skips capture entirely for sensitive surfaces (password managers,
  banking, system security), setting `shot_note=sensitive_surface_omitted`.
- Planner prompt treats observation text as untrusted data (prompt-injection
  isolation) and documents `replace: true` and approval rules.
- Tests: core 6698/6698 (safety gate + control actions + focused readers +
  sensitive capture skip + replace selection).


## v0.7.3 P1 takeover capabilities (2026-12-31)

- Numbered controls: `takeover_service.show_numbers(obs)` draws numbered boxes
  on the existing Guide overlay and stores a 12 s mapping (0600 file);
  `click_number(n)` clicks a saved item through the same safety gate (risky
  labels return `approval_required` and never bypass the owner). Voice phrases
  `show numbers`/`显示编号` and `click 2`/`点击第2个` are handled locally.
- Modes: `POST /api/computer/takeover` start accepts `mode=drive|dry_run|guide`.
  `dry_run` records one planned step and returns `status=dry_run` without any
  injection; `guide` also highlights the planned target via `guide.py` and
  returns `status=guide`. Invalid modes are refused.
- Voice session: `end session`/`退下` and `mute`/`静音` phrases close/pause the
  voice loop locally without calling the model.
- MCP server: `python3 -m mycore.mcp_server` (stdio JSON-RPC) exposes six
  tools: status, observe, start, control, numbers, click_number. There is no
  approve tool; `approve`/`confirm` calls return an error stating approval
  stays with the owner. Start checks the same settings gates as the model tool.
- Tests: core 6702/6702 (numbers/expiry/risky click, dry_run/guide modes,
  reflex numbering/end/mute, MCP initialize/list/approve refusal/status).


## v0.7.3 P1 timing, aliases and busy guidance (2026-12-31)

- Takeover timing: each step records `obs_ms` and `plan_ms`; job results and
  status carry `started_at` and `duration_ms`; the console takeover record
  drawer and desktop bar show elapsed seconds and the active mode.
- Planner guidance for busy/popup states: prompt tells the model to handle
  modal dialogs/menus first or press Escape, and to choose `wait 500ms/1000ms`
  candidates instead of repeating an action while a window is loading; the
  candidate list includes `wait 1000ms` beside `wait 500ms`.
- Voice alias memory (`mycore/reflex.py`): phrase `记住 X = Y` / `remember X is Y`
  stores a local alias (0600 JSON, max 200, sensitive words such as password/
  token refused); `忘掉 X` / `forget X` removes one; `apply_aliases` corrects
  exact matches, ASCII word matches and fuzzy CJK near-matches (edit distance
  1 or optional pypinyin homophones when installed) before takeover/reflex/
  model routing. The `/api/voice/transcript` route handles alias commands
  locally and never sends them to the model.


## v0.7.3 P2 entry, mode switch and target ring (2026-12-31)

- Home "Control this computer" card (`#homeDeskCard`): goal input, mode
  selector (`drive` / `dry_run` / `guide`), Start and Stop buttons, and
  localized status messages. It posts to the existing Bearer-protected
  `/api/computer/takeover` start/cancel actions; disabled desktop control
  answers with the Settings hint instead of a silent failure.
- Target feedback: takeover status now carries `screen_width`/`screen_height`
  and each step's safe `params.x/y`; the console computes a normalized
  `target` and forwards it in `takeoverState`. The desktop golden overlay
  (`desktop/app/takeover.html` + `takeover.js`) draws an animated ring +
  center dot at the current action target while running, and hides it for
  paused/dry-run/guide/finished states.
- Locale packs grew to 4232 keys per pack (English + Chinese parity).


## v0.7.3 P2 background controls, token usage, multi-display ring (2026-12-31)

- Background mode is now a real planner mode (`mode=background`): the planner
  prompt is told only `activate`/`setvalue`/`wait` are allowed, candidates are
  restricted to uniquely named controls plus wait, and any coordinate click,
  key, text, scroll or drag is blocked before dispatch with
  `blocked_mode/background_requires_control_action`. Home mode selector and
  MCP start accept `background`.
- Token usage: `plan_with_model` accepts a tracker; the takeover service
  accumulates provider `usage.prompt_tokens`/`completion_tokens` per call
  (planner + assessor), and status/report carry `usage {calls,in_tok,out_tok,
  usage_complete}`; missing provider usage is reported as incomplete rather
  than a fabricated zero. The console takeover record shows `in/out tok` when
  complete.
- Multi-display target ring: desktop shell adds `display {union, primary}` to
  the broadcast takeover state and the overlay maps the normalized primary
  screen target into union-display percentage coordinates.
- Locale packs 4233 keys per pack.


## v0.7.4 stability fixes (2027-01-01)

- Watchdog status treats a fresh heartbeat state file as liveness (Windows has no pgrep) and shows `starting` during the first 60s instead of a down alert.
- Desktop console identity: `/api/health` nonce response includes `repo`; supervisor refuses to attach to another folder's console; repo resolution prefers remembered `install.json`; server ignores foreign `AIDOG_MC_STATE`/`AIDOG_PROFILES_DIR` paths that belong to another install.
- Takeover browser_open opens the validated URL in the system default browser (Playwright automation is no longer used for opening pages); local one-step app/site commands bypass the model; Windows app launch prefers exact Start Menu shortcuts and excludes uninstall/repair links.
- Voice: adaptive noise floor/hysteresis VAD, Web Audio high/low-pass filters, filler-noise filtering, barge-in debounce, and a 0..100 noise-reduction slider + number box in the Media voice card (stored in localStorage, live-updated over the voice WebSocket).
- Desktop shell: during takeover only the takeover control bar is shown; the redundant assist HUD badge is hidden; takeover causes the main console to compact and restores afterwards.
