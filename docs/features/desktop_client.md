# Desktop Client (Electron shell)

Status: shipped in car E (`desktop/`, v0.5.30); **car HUB-25 (v0.5.181) gave
the window a door on the person's own desktop**; **the client model and the
voice-mode window landed in car HUB-7 (v0.5.167), and the token door
learned to name a reader instead of a line (car HUB-8b, v0.5.168)**. This page documents the
desktop shell only — the console it windows into is unchanged
([console_chat.md](console_chat.md)). All facts below were verified on this
machine (Linux/WSLg) on 2026-10-23; platforms we did not exercise are marked
as such, never claimed.

> **Which desktop document is this?** This one is the **shell**: the Electron
> process, the build recipes, the tray, the platform matrix and the manual
> checklists. The **product** — what the window looks like and what it is
> allowed to say — is [desktop_app.md](desktop_app.md).

## 1. Purpose

A thin native window around the **local** web console, plus a transparent,
always-on-top HUD strip — the desktop half of the client architecture
proposed in `docs/research/aidog_voice_and_clients.md` §C. The shell adds no
product logic of its own: no model calls, no data stores, no endpoints. It is
built entirely with free, open-source tooling (free-for-life rule: no paid
tier of any kind is touched — no auto-update service, no telemetry).

## 2. Architecture

```
  Electron shell  (desktop/main.js)
  +--------------------------------------------------------------+
  | main window 1282x860  -->  http://127.0.0.1:19167/  (console) |
  | HUD window 460x64     -->  /static/hud.html (frameless,      |
  |                            transparent, always-on-top)       |
  | tray: open console / show HUD / pin / quit (only tray quits) |
  | preload.js --> window.aidogShell bridge (contextIsolation)   |
  +-----------------------------+--------------------------------+
                                | ensure console: probe /api/health
                                v
  +--------------------------------------------------------------+
  | console supervisor  (desktop/supervisor.js)                  |
  |   attach = a console is already up  -> leave it alone        |
  |   spawn  = python3 server.py in {repo}/web (ready-poll ~10s) |
  |   stop   = kill ONLY the child we spawned, on exit           |
  +-----------------------------+--------------------------------+
                                v
  +--------------------------------------------------------------+
  | local console server  (web/server.py)  :19167                 |
  +--------------------------------------------------------------+

  repo lookup (desktop/repo.js):
  AIDOG_REPO env -> dev-relative (dirname/..) -> cwd and cwd parent ->
  last-known cache in Electron userData

  install lookup (desktop/install.js, car HUB-7 — the window is a CLIENT):
  AIDOG_REPO/AIDOG_HOME -> remembered <userData>/install.json ->
  beside the executable -> %LOCALAPPDATA%\AiDog / ~/AiDog / ~/Downloads/aidog-*
  -> miss: desktop/setup.html (choose the folder / download the product / retry)
```

## 3. File map

| Path | Role |
|---|---|
| `desktop/main.js` | main process: repo/install resolution, supervisor wiring, main + HUD windows, tray, IPC (incl. notifications), `--selftest` |
| `desktop/supervisor.js` | attach / spawn / stop-only-own; injectable fetch/spawn/port so tests never touch real ports |
| `desktop/repo.js` | candidate-order repo resolution with injectable fs/env |
| `desktop/preload.js` | `contextIsolation` bridge — `window.aidogShell` (opacity / pin / click-through / openConsole + change callbacks) |
| `desktop/install.js` | install discovery + how to start that install's console (bundled runtime or system Python) |
| `desktop/setup.html` | the install screen: a local install is required, pick the folder or download the product (car HUB-7) |
| `desktop/door.js` | the door on the desktop + the login item (car HUB-25): pure, injected `fs`/`shell`, no Electron import |
| `desktop/assets/tray.png` | tray icon (128×128 png) |
| `desktop/test/*.test.mjs` | `node --test` — 127 checks (repo + supervisor + install.js + door + packaging contract), all fakes, zero real ports |
| `desktop/package.json` | scripts + electron-builder `build` section |
| `desktop/README.md` | dev / selftest / pack quick reference |
| `web/static/hud.html` + `hud.js` | HUD control strip (console side, same-origin i18n) |
| `desktop/dist/` | build output (gitignored, never published) |

## 4. Commands

| Command | Result |
|---|---|
| `cd desktop && npx electron . --no-sandbox` | run the shell (root/WSL needs `--no-sandbox`) |
| `cd desktop && npm test` | `node --test` → **127/127** (repo + supervisor + install discovery, plus car HUB-11's four chrome legs: the car-J win32 leg, the wrap-up #14 hardening legs, and the car-HUB-7 client legs — discovery order, spawn-from-install, no-install/no-console, client-only packaging; fakes, no ports) |
| `cd desktop && npx electron . --selftest --no-sandbox` | end-to-end selftest → one line `SELFTEST {"ok":true,...}` + rc 0 |
| `cd desktop && npx electron-builder --linux dir tar.gz` | package → `desktop/dist/linux-unpacked/aidog-desktop` + `desktop/dist/aidog-desktop-<version>.tar.gz` (≈114 MB) |
| Windows side: `npm run pack:win` (in an isolated copy, see §4.1) | package → `desktop/dist/win/aidog-desktop-<version>-win.zip` (≈146 MB) + `win-unpacked/aidog-desktop.exe` |

Selftest flow: ensure console (attach or spawn) → open both windows → assert
the HUD bridge exists and an IPC opacity roundtrip works
(`setOpacity(0.7)` → `getOpacity() === 0.7`) → print one JSON line → exit
(~30 s hard cap). It never touches a console it did not spawn itself.

### 4.1 Windows build recipe (car J, verified 2026-11-03)

The Windows artifact is built **on Windows** (WSL drives it through
`cmd.exe`) so every step is native — no wine:

1. Sync `desktop/` (minus `node_modules`, minus `dist/`) into an isolated
   copy: `desktop/dist/win-src/` — the two platforms must never share one
   `node_modules/electron`.
2. On the Windows side: `npm ci` in that copy, then `npm run pack:win`
   (`electron-builder --win zip`).
3. If the Electron binary download stalls (GitHub release assets can crawl
   at ~24 KB/s on some networks), rerun with
   `ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/` — that is what
   this build used; npmjs itself was reachable directly.
4. Copy the zip to `desktop/dist/win/` (gitignored — binaries never enter
   git) and verify by running the built exe:
   `aidog-desktop.exe --selftest --no-sandbox` with `AIDOG_REPO` pointing
   at the install (the standalone zip has no repo beside it — see §8).
5. Distribution: attach the zip to the GitHub Release of the shipping
   version (`gh release create --attach`). CF Pages cannot host it (100 MB
   limit; the zip is ≈146 MB).

## 4.2 The door on the desktop (car HUB-25, owner decree 2026-12-15)

> After installing, the person must be able to **double-click something on
> their own desktop** and get the window back.

Before this car the only way back was the tray — invisible if you did not know
it exists, and the first thing Windows hides when the status area overflows. A
window you cannot find is a window you close once and forget.

`desktop/door.js` decides three things, and it is pure (injected `fs`/`shell`,
`node --test` proves it without launching Electron):

| Question | Answer |
|---|---|
| what does the door point at? | a portable build → `PORTABLE_EXECUTABLE_FILE` (its `process.execPath` is a temp copy that is re-extracted every launch); a packaged build → its own exe; a development run → **nothing** |
| do we write it? | no door → create; a door that still opens → **left exactly where the person put it**; a door pointing at a version an upgrade deleted, or an unreadable `.lnk` → replace |
| how does each platform spell it? | Windows `.lnk` (`shell.writeShortcutLink`, `appUserModelId: im.aidog.desktop`); Linux `.desktop` entry written 0755 with `Exec=`/`Icon=`/`StartupWMClass`; macOS → nothing, the `.app` in `/Applications` **is** the door |

It runs in `app.whenReady()` **before** the console is resolved: the door has to
exist even when the brain never answers, because "double-click it again" is
exactly what a person tries then. Every outcome is one line
(`desktop door: create (…) — first time: …`) and a returned `{action, path,
target, reason}`; a failure is a sentence, never a throw.

The tray menu gains **`Put a shortcut on my desktop`** (Windows/Linux) for the
person who deleted it, and **`Start with my computer`** — a checkbox, off until
asked. Starting itself at login is NOT automatic: a product that plants a
startup entry without a word is the thing this product refuses to be. A
portable build registers the portable exe for the login item too (registering
the temp copy would point Windows at a folder it deletes on exit).

Packaging: `door.js` is in `build.files` and in the pre-pack guard
(`scripts/require-client-only.mjs`), so a door that is not packed cannot ship —
a shortcut feature that silently disappears from the installed build is worse
than none.

**Manual check (Windows, 30 s):** unpack the portable exe, run it once, look at
the desktop — `AiDog Desktop` is there; double-click it with the window closed
and confirm it comes back; right-click the tray → `Put a shortcut on my
desktop` → the file reappears even after you delete it.

## 4.3 Motion follows the person's own setting (car HUB-26)

The docked bar slides open and closed over `TWEEN_MS` (170 ms). A person who
turned on **Reduce motion** did so because motion makes them ill, and a widget
they installed for one sentence is exactly where that costs them something.

`desktop/hudframe.js` answers with a **duration**, not a branch:
`tweenMs(reduced, ms)` is `0` when the system asked for less motion, and `0`
feeds straight into `hudTween`, whose `elapsed >= ms` leg is already exact — so
"instant" is the target on the very first frame, never "one pixel short until
the next tick". A zero duration skips the interval entirely.

The reading comes from Electron's `systemPreferences.getAnimationSettings()`
(macOS/Windows only). Everywhere else, and on any failure, the motion stays ON:
the conservative side of a wrong answer is the animation the design chose, not
a silent behaviour change. The console itself needs no wiring — its stylesheet
already kills `animation`/`transition` under `prefers-reduced-motion`, and
`app.js` reads the same media query for its scrolls and typing.

## 4.4 Closing the window says where it went (car HUB-27)

`X` does not quit: the everyday window hides to the tray, so the HUD and the
console keep working. That is right for a companion and **wrong for a person
who has never met it** — the window vanishes and from their side the app either
quit or broke, because after the close there is no screen left to explain.

So the first close explains itself, once:

- one notification (`Still running in the tray … Click the dog to come back, or
  use its menu to quit`), never a modal dialog (a dialog on close is the thing
  people hate about Windows apps);
- the "already told them" flag is one small file in the app's own `userData`
  (`tray-hint.json`, `{"asked":true}`) — no window state, no install path, no
  credential;
- never in `--selftest`, which must stay one line on stdout;
- never on a platform that cannot show a notification, and never twice even if
  the rewrite fails (a repeated hint is how a hint becomes noise).

The decision itself is pure (`desktop/trayhint.js`): `shouldTell({askedBefore,
selftest, supported})` over three facts, and a hostile or unreadable flag file
reads as "not asked yet" — telling somebody twice is worse than telling them
once more than strictly needed, and staying silent is what this car fixes.

## 4.5 The tray speaks the console's language (car HUB-28)

The console is bilingual; the shell's tray menu was seven hard-coded English
labels. So a person who switched the console to Chinese got a Chinese window and
an **English tray** — and the tray is exactly where HUB-27's notification sends
them ("click the dog"), which makes an unreadable tray a dead end for the person
who needed it most.

One authority for words, two surfaces: the **page** resolves the labels with the
same `t()` every other string uses (`trayLangSync()` in `app.js`, called at the
end of every `loadLang()`) and hands them over the bridge
(`window.aidogShell.setTrayLang`); the **shell** only renders them.

The shell's half is distrustful by design (`desktop/traycopy.js`):

| Input | Result |
|---|---|
| nothing / not an object / a string | the seven English defaults (a menu, not a blank bar) |
| a blank, non-string or oversized label | that row falls back to English, bounded at 48 characters |
| a label with newlines or tabs | flattened to one line (a two-line menu item is one nobody can see) |
| an unknown key (`openTerminal`) | dropped — the label set is **closed**, so a page cannot add a row to the shell's menu |

Nothing is stored on disk: the page re-sends on every language load, which is
also how a switch reaches the tray without a restart. Outside Electron
`window.aidogShell` does not exist and the call is two field reads.

The pack keys are `tray.open` / `tray.console` / `tray.hud` / `tray.onTop` /
`tray.shortcut` / `tray.autostart` / `tray.quit`, present in both packs.

## 5. Behavior matrix (verified 2026-10-23)

| Mode | Trigger | Observed result |
|---|---|---|
| **attach** | console already serving on 19167 | probe succeeds → `console:"attached"`; that server is left running on exit |
| **spawn** | no server, repo found (`AIDOG_WEB_PORT=19167` trial) | spawns `python3 server.py` in `{repo}/web` → `console:"spawned"`; child killed on exit — no leak |
| **no repo** | fresh `XDG_CONFIG_HOME`, cwd outside the repo, no `AIDOG_REPO` | `SELFTEST {"ok":false,"stage":"repo","repo":null}` rc=1; `error.html` shown with honest guidance |
| **attach (Windows)** | console serving in WSL2 on 19167, zip extracted on Windows | probe succeeds via WSL2 localhost forwarding → `console:"attached"` (selftest green, 2026-11-03); a down console fails fast with the attach-only message (car-J win32 gate), never a spawn attempt |

## 6. Platform support & verification

| Platform | Built | Verified | Notes |
|---|---|---|---|
| **Linux (WSLg, `DISPLAY=:0`)** | ✅ `dir` + `tar.gz` | ✅ both the unpacked binary and the tar-extracted binary run `--selftest --no-sandbox` green | transparency needs a compositor; WSLg confirmed working |
| **Windows** | ✅ `zip` (portable, `aidog-desktop-<version>-win.zip` + `win-unpacked/`) | ✅ 2026-11-03: built natively (WSL → cmd.exe, Node 22) and the shipped exe ran `--selftest` → `SELFTEST {"ok":true,"console":"attached",...}` rc 0 | plain alpha transparency only (`setOpacity`), no `vibrancy`; attach-only by design (car-J gate) — the console stack runs in WSL2; **unsigned** (no code-signing cert) |
| **macOS** | ✅ `zip` (`aidog-desktop-<version>-mac-{arm64,x64}.zip`, built 2026-12-12 on this repo's own Linux host via `electron-builder --mac dir` + `deploy/mac_zip.py`) | ✅ 2026-12-12 on a real Apple-silicon Mac (macOS 26.5.2, 2560x1600): unpacked, `xattr -dr com.apple.quarantine`, launched, attached to a local console, all four layouts drawn, native IPC round-trips, no page errors (§9.2 has the receipts) | `vibrancy:'ultra-dark'` runs on `darwin` without error, but every layout paints an opaque surface, so the effect is currently invisible — recorded, not claimed (see §9.2). **unsigned, unnotarized** |

Transparency mechanics (as shipped): frameless window + `transparent:true`
(unfilled area is a hole) + `setOpacity(0.2–1.0)` — best-effort per platform
(try/catch; the per-window JS value is the `getOpacity` authority).
`vibrancy` is applied **only on darwin**; Linux/Windows fall back to plain
alpha transparency. Click-through uses
`setIgnoreMouseEvents(true, {forward:true})`. Always-on-top is
verified-at-implementation (tray menu + HUD window).

## 7. Locale / i18n

The HUD is served same-origin by the console and reads
`/static/i18n/{lang}.json` (localStorage `aidog_lang`, `en` fallback,
`data-i18n` pattern like `app.js`). Car E added **8 `hud.*` keys** in both
`en` and `zh` — packs were **1654/1654** at car E (the cumulative key ledger
lives in `tmp/e2e_car_e.py` `LOCALE_KEYS`, which reads the pack on disk;
1224 at car D, 1156 at the 0.5.56 restyle stage 2, 795 at the 0.5.53 i18n
completion; **2040/2040 today**). Without the bridge
(`!window.aidogShell`) the HUD shows an "unsupported" hint and hides its
controls, so opening `hud.html` in a plain browser does not break.

## 8. Honest limitations

- **Shell-only package.** The build bundles no Python and no web assets. It
  needs a local install — `AIDOG_REPO` set, or cwd started near the install —
  otherwise it shows `error.html`. Full function = shell + local console.
- **Icon.** The Windows build sets `win.icon` = `assets/icon.ico`
  (generated from the product logo, 7 sizes). Linux ships the default
  Electron icon: the tray png is 128×128 and electron-builder wants ≥256 for
  `linux.icon`. Cosmetic, stated rather than hidden.
- **No signing / notarization.** Distribution artifacts are local build
  products; nothing is code-signed or notarized for Windows/macOS stores —
  the Windows zip is unsigned by design (a portable, no-installer artifact).
- **No auto-update, no telemetry** added by the shell.
- **macOS: built and verified on real hardware (2026-12-12)** — see §6 and
  §9.2. The zip this project used to ship for macOS was **dead** (a walker
  that skipped directory symlinks; see §9.2 item 1): the new
  `deploy/mac_zip.py` is the only writer of a mac archive now. Windows
  is built and selftest-verified (§6, car J), but it is attach-only: the
  console stack still runs in WSL2/Linux.
- **Quit lives in the tray menu only** (closing the main window hides to
  tray). Deliberate: no quit button in the HUD page, and no quit bridge API
  was invented for it.
- **Electron reinstall behind a proxy:** binary download needs
  `ELECTRON_GET_USE_PROXY=1 GLOBAL_AGENT_HTTPS_PROXY=$https_proxy node node_modules/electron/install.js`.
  On Windows builds where GitHub release assets crawl, use
  `ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/` instead (§4.1).

## 9. Manual test checklist (Windows / macOS)

This checklist exists for **manual, on-device verification**. Automated
`--selftest` runs already exist and are recorded (§4, §5) — they cover the
repo lookup, console attach, and an opacity roundtrip, but not visuals,
interaction, or day-to-day use. An unchecked box means **not verified**;
nothing below may be described as verified until it is checked.

### 9.1 Windows (manual)

**Owner acceptance (2026-11-27)**: the owner tested the shipped portable zip
on a real Windows machine and reported *"Windows HUB 可用，与web端功能一样"*
(Windows HUB usable; feature parity with the web console). The boxes below
are checked on the basis of that on-device test; the two specific scenarios
the statement does not cover (fresh-environment `error.html`, optional
high-DPI/multi-monitor) remain unchecked and are the only Windows items left
open.

Prerequisite: the portable zip `aidog-desktop-<version>-win.zip` built
2026-11-03 (§4.1), extracted to any folder. The Windows shell is
**attach-only** (it attaches to the console running in WSL2, it never spawns
the stack itself) and is **unsigned** (§6, §8).

- [x] Extract the zip and launch `aidog-desktop.exe` — it starts with no
      installer and no build step.
- [x] With the console already serving in WSL2, the shell attaches and the
      console renders (attach-only path; a stopped console fails fast with
      the attach-only message, never a spawn attempt).
- [x] The opacity slider on the HUD strip visibly changes window
      transparency (`setOpacity`, 0.2–1.0; plain alpha, no vibrancy on
      Windows).
- [x] The always-on-top (pin) toggle from the tray menu / HUD takes effect
      and releases.
- [x] The tray menu works: open console, show HUD, pin — and **Quit lives
      only in the tray menu**.
- [x] Closing the main window hides it to the tray (it does not quit the
      shell).
- [ ] With no repo resolvable (fresh environment, no `AIDOG_REPO`), the
      shell shows `error.html` with the `AIDOG_REPO` guidance instead of a
      blank window or a crash.
- [x] The HUD/console language follows the console's language setting
      (en/zh, `hud.*` keys — §7) after switching it.
- [x] A full session of ordinary use: no crashes, no console errors, no
      orphaned processes after Quit.
- [ ] (Optional) Behave sanely at high DPI and across multiple monitors
      (window position/scale after moving between displays).

### 9.2 macOS — build prerequisites, then manual checklist

**Build paths (0.5.131): hosted runner, or a real Mac):**

- The macOS shell was **never built** before 0.5.131 (§6: `desktop/package.json`
  shipped only the `linux`/`win` targets; a Linux host cannot compile a mac
  target). The build now runs on a **hosted macOS runner**:
  `.github/workflows/desktop-build.yml` (Actions → *Desktop shells* → Run
  workflow, or automatically on a `v*` tag) packages `dmg` + `zip` for
  `macos-latest`, `zip` for Windows and `tar.gz` for Linux, and uploads them
  as **workflow artifacts** (14-day retention). The macOS artifact is whatever
  architecture the runner is — `macos-latest` is currently **arm64**, which
  matches the macOS 26 arm64 console verification; an Intel Mac builds from
  source with `npm run pack:mac`. Artifacts are deliberately
  *not* release assets: publishing a binary is an owner decision, and the
  macOS shell is still unverified on real hardware — this checklist is what
  closes that.
- The workflow stamps `desktop/package.json`'s version from `VERSION` at build
  time (the hand-kept `0.5.73` had drifted 57 releases behind the product) and
  sets `CSC_IDENTITY_AUTO_DISCOVERY=false`, so it never pretends to sign.
- Or build on the Mac yourself: `cd desktop && npm ci && npm run pack:mac`
  (run 47787651761: all three platforms green, artifacts
  `aidog-desktop-macos` 239 MB / `-windows` 153 MB / `-linux` 120 MB).
- The package is **unsigned and unnotarized** (§8): on first open,
  right-click → Open, or `xattr -dr com.apple.quarantine <app>`, or allow the
  locally built app in system settings.
- The package is **unsigned and unnotarized** (§8): on first open,
  right-click → Open, or allow the locally built app in system settings.
- The product core (Python + tmux runtime) is already known to work on
  macOS 26 arm64 (verified 2026-11-12 with Miniconda + conda tmux) — that
  covers the console underneath, **not** the Electron shell below.

**Manual checklist (aligned with Windows) — EXECUTED 2026-12-12** on a real
Apple-silicon Mac (macOS 26.5.2, 2560x1600, over SSH + a CDP tunnel; the
console underneath was the 0.5.171 portable build (the window itself later updated to the 0.5.172 build) on `127.0.0.1:19167`):

- [x] `electron-builder --mac dir --arm64` produces a runnable app, and
      `deploy/mac_zip.py --verify` produces the archive: **125.7 MB, 271
      entries (257 files, 14 symlinks)**, every symlink round-tripped and
      resolving. *(The archive this project shipped before this car was
      **dead**: the old walker skipped directory symlinks, so
      `Contents/Frameworks/Electron Framework.framework/Versions/Current`
      dangled — found by installing it. `mac_zip.py` is now the only writer
      of a mac archive; never `electron-builder --mac zip`, whose zip target
      comes out at 354 MB with the same symlink damage.)*
- [x] The unpacked app launches and attaches to the running local console
      (`xattr -dr com.apple.quarantine` first, since it is unsigned): the
      window loads `http://127.0.0.1:19167/app` and the bar
      `…/app/hud.html`, and both are visible over CDP.
- [~] Transparency: the **mechanical** contract round-trips on darwin
      (`getOpacity()` 1 → `setOpacity(0.55)` → reads back 0.55;
      `setOpacity(9)` clamps to 1; restoring 1). **The visual half is not
      claimed**: this session had no window-server screen-capture context
      (`screencapture` → *could not create image from display*), so
      "the slider visibly changes transparency" still needs one human look.
- [x] **vibrancy**: the `darwin` branch (`vibrancy:'ultra-dark'`) **ran
      without error** — the window was created and painted. Observation,
      recorded rather than claimed: every layout paints an opaque surface, so
      no vibrancy is visible today; turning it into a visible effect is a
      design decision, not a bug fix.
- [x] Always-on-top pin: `getAlwaysOnTop()` false → `setAlwaysOnTop(true)` →
      true → false.
- [x] Tray (menu bar) exists — the boot log has **zero** `tray unavailable`
      lines — and ⌘W (the Close Window menu item, `win.on('close')`) takes
      the window **off screen without quitting**: after ⌘W the app process is
      still alive and both page targets still respond. *(A script-initiated
      `window.close()` destroys that window's webContents instead — one
      undocumented Electron 39 difference, not reachable by a person; the
      hide-to-tray path a person uses is the ⌘W / red-button one.)*
- [x] Language follows the console's en/zh setting **without a reload**
      (car HUB-10): `POST /api/settings {"language":"zh"}` → the open window
      is Chinese within one 10 s poll (measured 4 s; title bar, orb sentence,
      input placeholder and the HUD bar all switched), and back to en in 1 s.
- [x] A fenced code block is a **real block** on the real Mac (car HUB-10):
      an answer quoting `aidog --version` draws one `<pre class="md-code">`
      with its indentation and line breaks intact, and `document.body.innerText`
      contains no ` ``` ` anywhere.
- [x] ⌘K opens the command palette on the real Mac: the overlay takes focus in
      its own input (`bPalInput`), and its rows are the window's real verbs
      (open the console, new conversation, the four layouts with their ⌘1..⌘4,
      pause, settings, the current model).
- [x] The key door states the right sentence for this install: `/api/setup`
      reports `token_set: true`, so the door says
      *"This console already has a key — paste it above"* rather than offering
      to mint a second one.
- [x] **One window, one frame** (car HUB-11): on the shipped build
      `window.outerHeight - window.innerHeight` is **0 px** — the native title
      bar is gone (`titleBarStyle: "hiddenInset"`), the page's own row is the
      title bar, `#winCtl` is `display:none` on darwin, and `#winLights` holds
      a 74 px empty reservation for the system's traffic lights. Before the
      car the same 1282×860 window measured **82 px** of native chrome (the
      second bar the owner saw) with three page-painted dots under it.
- [x] **One click install** (car HUB-12): on a machine with no `~/AiDog` the
      install screen's first button downloads THIS machine's console artifact
      (`releases/latest/download/<asset>`), unpacks it into `~/AiDog` and opens
      the app — proven by the desktop gate (`desktop/test/fetch.test.mjs`) and
      once end-to-end against real local HTTP with the real shipped archive
      (local run, not a repo suite: version read back from the folder,
      `web/server.py` and `Start AiDog.command` present, no
      `.aidog-install-*` left behind), and by the frontend gate on the page
      itself. A machine that
      already has `~/AiDog` is refused, never merged.
      **Executed on a real Mac (arm64, macOS 26.5.2) with an empty home**:
      launched with `HOME=/tmp/fakehome`, clicked the button, watched the bar
      go 0 → 34% → 100%, and `/tmp/fakehome/AiDog` held `VERSION` 0.5.173,
      `web/server.py`, `Start AiDog.command` and no work folder; the window
      then attached to the console on 19167. Re-run on the same Mac at 0.5.174
      it failed — because that Mac's network blocks `github.com` (40 s timeout
      twice while `api.github.com` answered in 1.2 s) — which is what car
      HUB-13 (0.5.175) exists for: the API road then delivered the identical
      19,831,627 bytes in 8 s. A first-time failure therefore now reads
      `direct: ETIMEDOUT | api: HTTP 403` in the small box under the sentence,
      and a first-time success can come from the second road.
- [x] A full ordinary-use session: no crashes (**0 page errors** across every
      probe), and no orphaned processes after Quit.
- [ ] (Optional) Behave sanely at high DPI and across multiple monitors
      (window position/scale after moving between displays) — **not
      exercised**: this window was driven through CDP, never with a mouse on
      two displays.

`[~]` = the mechanical half verified, the visual half explicitly not
claimed. Until every box above for a platform is checked, the §6 table keeps
that platform's Verified status as-is ("selftest" / not verified); only a
fully checked checklist may upgrade it to "manual acceptance" — macOS is at
**"manual acceptance, two open items"** (opacity is visual-only; multi-monitor
is optional), and the §6 note says exactly that.


## Car HUB-29 (0.5.188) — the console page shares one frameless title row

Opening the console from the Desktop window navigates the same `hiddenInset`
Electron window to `/`. On macOS the system traffic lights then floated over
the console's first sidebar item ("Overview"). The console now detects the
preload bridge before first paint (`html.shell-host`,
`data-shell-platform`), draws a 38px title row (`#shellBar`) that reserves
the 74px traffic-light footprint on macOS (and provides drag plus real
minimize/maximize/close-to-tray buttons on Windows/Linux where the window has
no native frame), and offsets the sticky topbar/sidebar below it. A plain
browser never sees the row.


## Car VOICE-5 (0.5.190) — automatic product + shell upgrade, startup switch

- `settings.update.auto` ships **true**; switches live in the console's
  AiDog Desktop card and the Desktop settings sheet. When an update is
  available at window open, the window stages the new folder, calls
  `POST /api/update/activate` (same-path swap keeping settings/state/data/
  profiles/secrets), waits for the new console on the same port, then asks the
  Electron shell to self-update. Shell artifacts are replaced after process
  exit by a detached helper (`desktop/selfupdate.js`): Windows portable exe or
  macOS `.app`, then the new app is relaunched. Linux replaces the product
  folder only. Old shells (<=0.5.189) lack the self-update IPC, so a one-time
  manual Desktop install of 0.5.190 is required before future shell
  self-updates can work.
- The tray already had "Start with my computer"; the same OS login item is
  now exposed as `#deskAutoStartRow` / `#bAutoStartRow` in the console and
  Desktop settings when the shell bridge supports it.
- Manual checklist additions for the next real-machine pass: exercise the
  auto-upgrade switch on Windows/macOS, verify the progress bar and shell
  relaunch, and verify the auto-start item survives a reboot. The previous
  macOS manual status (functional legs executed; opacity visual and
  multi-monitor optional items remain) is unchanged.
