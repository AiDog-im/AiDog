# aidog-desktop -- I'm AiDog desktop shell

An Electron shell around the **local** I'm AiDog web console:

- **Main window** (1280x860) loads the local console at `http://127.0.0.1:19167/`
  (port honors `AIDOG_WEB_PORT`).
- **HUD window** (460x64, frameless, transparent, always-on-top, top-right)
  loads `/static/hud.html` -- opacity / pin / click-through controls.
- **System tray**: open console, show HUD, always-on-top checkbox, quit.
- **Close = hide to tray**; only tray *Quit* exits (and stops a console the
  shell spawned itself -- a pre-existing console is never killed).
- Repo discovery: `AIDOG_REPO` env -> dev checkout next to this app -> cwd and
  its parent -> last-known cache in the Electron userData dir -> honest
  `error.html` page.
- Opacity / always-on-top / click-through over a `contextIsolation` bridge
  (`window.aidogShell`, see `preload.js`).

This package is a **shell only**: it contains no Python and no web assets.
A complete local install is required for full function.

## After install — next steps

The shell has no installer script of its own (the portable archive is
extract-and-run): on launch it resolves the local install, ensures the
console (attaches if healthy, spawns it if not) and opens the console
itself, so the console's first-run checklist is the guidance a user sees
on screen. The shell also prints the same four lines every install path
ends with (`deploy/install.sh` `next_steps()`, `aidog setup`) on its own
terminal output after a successful launch — same wording, never a second
format:

```
console:   http://127.0.0.1:19167
first:     open the console and send one message in Chat
bot:       Settings -> Telegram (token + allowlist) — or run:  aidog setup
status:    aidog setup --check
```

The URL is the resolved one — `AIDOG_WEB_PORT` env, then `web/port.local`,
then the `19167` default (same chain as `web/server.py`), never a
hardcoded guess. When no install can be found the shell shows `error.html`
instead and prints no card, because there is no console URL to promise.

## Run (dev)

```sh
npm start
```

Needs a display. On root / WSL you must pass `--no-sandbox`:

```sh
npx electron . --no-sandbox
```

## Selftest

```sh
npm run selftest          # electron . --selftest --no-sandbox
```

Ensures the console (attach or spawn), opens both windows, asserts the HUD
bridge (`window.aidogShell`) and an IPC opacity roundtrip
(`setOpacity(0.7)` -> `getOpacity() === 0.7`), then prints exactly one line:

```
SELFTEST {"ok":true,"repo":"...","console":"attached","preload":true,"ipc":true}
```

Exit code 0/1, hard cap ~30s. It never kills a console it did not spawn.

## Tests

```sh
npm test                  # node --test test/*.test.mjs (pure fakes, no ports)
```

## Pack (Linux)

```sh
npm run pack:dir          # electron-builder --linux --dir  -> dist/linux-unpacked/
npm run pack:tar          # electron-builder --linux tar.gz -> dist/*.tar.gz
npm run pack:win          # electron-builder --win zip      -> dist/*-win.zip (run on Windows)
npm run pack:mac          # electron-builder --mac          -> dist/*.dmg + dist/*.zip (run on macOS)
```

**macOS (0.5.131):** the mac target is real build configuration and now has a
build path that needs no Mac in front of you — the hosted workflow
`.github/workflows/desktop-build.yml` (Actions -> *Desktop shells* -> Run
workflow, or automatically on a `v*` tag) packages `dmg` + `zip` on
`macos-latest` and uploads them as workflow artifacts. `macos-latest` is
currently **arm64** (an Intel Mac builds from source). It is **unsigned** (no
Apple Developer ID), so the first launch needs right-click -> Open, or
`xattr -dr com.apple.quarantine <app>`. The shell is still **unverified on
real macOS hardware** — `docs/features/desktop_client.md` §9.2 is the
checklist that closes that, vibrancy included.

Packaged output is still a shell: set `AIDOG_REPO` (or start it from the
install directory) so it can find the local console.

## Honest notes

- **Linux is verified in this environment** (WSLg, Electron 45). The Windows
  shell was verified natively (2026-11-03); the macOS shell now *builds* on a
  hosted runner but is **not verified on real Mac hardware yet**.
- No `linux.icon`: the project favicon is 128px (too small for the 256px
  Linux icon requirement), so the packaged app uses the **default Electron
  icon**.
- Re-installing Electron binaries behind a proxy requires
  `ELECTRON_GET_USE_PROXY=1` (plus the usual `GLOBAL_AGENT_HTTPS_PROXY` /
  `HTTPS_PROXY`).
- `setOpacity` support varies by platform; the shell always remembers the
  requested value per window and applies it best-effort.
