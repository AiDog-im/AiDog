# Optional desktop performance backend — user-installed DeskDive

AiDog keeps its built-in desktop backend (PowerShell / UIA / screencapture /
Quartz) as the default and always-available path. The optional performance
backend lets an owner who installs DeskDive themselves route screen capture
through its native engine for lower latency, while every safety rule stays in
AiDog's own layer.

## What it does

- **Discovery first, plus explicit one-click install.** `mycore/deskdive.py` looks for a user-installed `deskdive` binary (`AIDOG_DESKDIVE_BIN`, the documented install folders, then `PATH`). AiDog never bundles, auto-starts on install, or auto-updates it, and release archives contain no DeskDive files. When missing, the console offers an explicit ONE-CLICK INSTALL DESKDIVE button (`POST /api/computer/backend {action:"install"}` or `/computer backend install`): it downloads only the pinned official release archive, verifies the archive SHA256 against the pin BEFORE unpacking, extracts only the matching binary, verifies the binary SHA256, installs it in the user-local folder, and enables it. No background download or automatic update runs anywhere.
- **Hash before execution.** The binary's SHA256 is computed before the file
  is ever run. A hash matching the pinned official v0.5.2 build for this
  platform verifies immediately. Any other hash stays `unverified` and is
  not executed until the owner explicitly trusts that exact hash (two-click
  confirmation in the console or `/computer backend trust`), stored at
  `<state>/computer/deskdive_trust.json` with mode 0600. Replacing or editing
  the binary changes the hash and invalidates the trust.
- **MCP stdio capture.** After verification, a persistent
  `deskdive mcp --headless` child answers the documented `desktop_observe`
  MCP tool; AiDog parses the returned JPEG and saves it in the existing
  screenshot ring (`shot-*.jpg`) with the same normalized geometry. The
  child receives a minimal allowlisted environment (never AiDog tokens or
  secrets), has bounded replies/timeouts, and is terminated when disabled.
- **Automatic honest fallback.** Any DeskDive failure (missing, unknown hash,
  timeout, MCP error, bad image, child exited) keeps or returns the built-in
  backend. The screenshot result carries `backend: builtin` with
  `fallback: true`; nothing is reported as successful when DeskDive failed.
- **Approval layer unchanged.** DeskDive speaks only through the capture
  primitive. High-risk input still goes through `computer_use` plans and
  owner approval, physical-takeover pause, and own-window capture exclusion;
  no DeskDive tool can click, type or approve from the model.

## Surfaces

- `mycore/deskdive.py` — discovery, SHA256 pins (`v0.5.2`, MIT OR Apache-2.0),
  local trust file, `--version` probe, JPEG/PNG inspection, MCP stdio
  session and `desktop_observe` parser.
- `mycore/desk_backend.py` — unified facade: `status`, `verify`,
  `trust_detected`, `capture`, `close_session`, and the built-in fallback.
- `mycore/computer_use.py` — `computer_use.backend` is `builtin` (default)
  or `deskdive`; unknown values are refused by name.
- `web/server.py` — `GET /api/computer/backend` (tokenless status read),
  `POST /api/computer/backend` (Bearer: `verify | trust | enable | disable | install`).
- Console Eyes card — shows missing / unverified / verified / enabled /
  error / fallback with version, shortened SHA256 and license, and offers
  CHECK AGAIN, ONE-CLICK INSTALL DESKDIVE (when missing), TRUST THIS
  HASH (double confirmation), ENABLE HIGH-SPEED BACKEND, USE BUILT-IN
  BACKEND.
- Telegram — `/computer backend [status|verify|trust|on|off|install]`.
- `docs/third_party/DeskDive.md` + `DeskDive-NOTICE.txt` — attribution,
  license and the pinned official release/binary hashes.

## JPEG shots without a conversion pass

DeskDive returns HUD-free JPEG observations. The screenshot ring now keeps
`shot-*.png` and `shot-*.jpg`; the preview endpoint serves the matching
content type; `guide.image_size` reads PNG IHDR or JPEG SOF dimensions; and
`screensense._data_url` labels the data URL as `image/jpeg`. Tesseract and
vision endpoints already accept JPEG, so no image conversion dependency is
added to the bundled runtime.

## Safety rules

- **No automatic acquisition** — no bundler, no background download, no updater; only an explicit user-clicked one-click install of the pinned official release (archive + binary SHA256 checked before use).
- **Exact-hash trust** — pinned official hashes, or explicit local trust of
  the exact detected hash; a changed file is rejected.
- **Fail-closed** — unverified/missing/crashed/malformed output falls back to
  the built-in backend with an honest reason.
- **Least privilege** — allowlisted child environment, no AiDog credentials,
  no arbitrary paths from the caller, bounded image bytes/timeouts.
- **Outer approval stays** — DeskDive only accelerates capture; input and
  control still require the existing owner approval and takeover checks.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **6707/6707** ·
  `python3 tests/web_console_p3.py` → **1450/1450** ·
  `python3 tests/frontend_touch4.py` → **1536/1536** · locale packs **4233**
  keys per pack.

The lanes: core `deskdive:`/`backend:` (27 legs — hash-before-run, pin/trust
verification, changed-hash invalidation, status/fallback, JPEG size, MCP
result parsing, fake MCP stdio session, JPEG ring storage, fallback, and
Telegram commands); smoke +6 (tokenless read, gated actions, invalid action,
verify/disable, invalid settings enum); frontend BK-1..BK-7 (all card states,
double-confirm trust, enable/disable, Chinese copy).
