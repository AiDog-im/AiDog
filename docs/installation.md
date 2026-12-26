# Installation — I'm AiDog

One command provisions everything the repository cannot ship (credentials and
machine-local config are gitignored on purpose), boots the runtime, and tells
you — by **name**, never by value — exactly what still needs a human.

## Prerequisites

| Need | Why | Notes |
|---|---|---|
| **Windows 10/11 (x64, native)** | **no prerequisites** | Use the portable zip, the official PowerShell installer (`deploy/install.ps1`), or the native desktop exe. Embedded Python and voice runtime are bundled; **no WSL2, no system Python, no Node, no administrator rights, no reboot**. |
| Linux (or optional WSL2 dev) + bash | runtime (tmux sessions, watchdog) | On Linux/macOS clone normally; if you deliberately use WSL2 for development, clone inside WSL's native filesystem (e.g. `~/aidog`) — a Windows-drive mount rejects `chmod` and breaks tmux. Windows users do **not** need WSL2 for AiDog. |
| Python **3.10+** (Linux/macOS source route only) | console, services, quality gates | `python3 --version`; Apple's stock interpreter is 3.9 — use Miniconda (see [macOS](#macos)). Windows native packages already include Python. |
| `tmux` (Linux/macOS source route only) | process supervision | **auto-bootstrapped by `install.sh` when missing** — a user-space copy under `~/.local` with no administrator rights (Debian/Ubuntu/WSL; manual fallback: `sudo apt-get install tmux`) · macOS: `conda install -y -c conda-forge tmux` (no sudo). Not needed on native Windows. |
| `git` | clone + version updates | optional; archives can run without it |
| A model endpoint | chat/brain | any OpenAI-compatible endpoint — see [Model backend](#model-backend); Zhipu's base ends in `/api/paas/v4` (not `/v1`, no trailing slash) |
| A Telegram bot token | chat channel | from @BotFather — see [Credential slots](#credential-slots); **optional for a channel-only install** (no TG token + ≥1 enabled non-TG channel, e.g. Feishu — see [channels.md §10](features/channels.md)) |

## Quick start

```bash
git clone https://github.com/AiDog-im/AiDog.git aidog && cd aidog   # public repo: no credentials required
bash deploy/install.sh                           # <- the one command
aidog setup                                      # guided wizard: fill the slots it lists
aidog setup --check                              # any time: read-only status (0/2/1)
```

The installer is **idempotent** — it never overwrites files you already have,
so re-running it is always safe (it doubles as the repair/verify command).

Exit codes: `0` ready · `2` installed but credentials/backend pending
(fail-closed by design, nothing broken) · `1` hard failure.

## Setup wizard

`aidog setup` (no flags) walks every slot interactively instead of leaving you
with `$EDITOR secrets.env`:

- **filled slots are reported and kept** (`NAME set (len N)`) — the wizard
  never overwrites; rotate a value by editing `secrets.env` yourself;
- **empty slots are prompted** — secrets use hidden input on a TTY, and no
  value is ever echoed back (output carries slot names and lengths only);
- **each answer is validated** (token format, comma-separated ids, http(s)
  endpoint …); an invalid answer is retried up to 3× with the reason, then the
  slot stays empty (fail-closed);
- **every write is read back and syntax-checked** (`own-line KEY=value` for
  `secrets.env`, JSON re-parse for `web/settings.json`);
- **one explicit region question** — `region [global/cn]` (ENTER keeps the
  current value): a local feature-visibility choice, never detected (no
  geo/locale probing); under `cn` the Telegram slots become optional in the
  report;
- at the end it offers to run the installer (doctor + boot + verify), or skip
  with `--no-boot`.

Non-interactive variants (CI / scripted):

| Command | Behavior | Exit |
|---|---|---|
| `aidog setup --check` | read-only slot + format report, creates nothing | `0` ready · `2` pending · `1` broken |
| `aidog setup --yes` | the idempotent installer (provision + boot + verify) | installer's `0/2/1` |
| `aidog setup --yes --no-boot` | provision + report only, never boots | `0/2` |

A non-TTY `aidog setup` (no flags) falls back to `--yes`, so scripts keep the
old provision + boot + verify behavior without ever blocking on a prompt.

## Windows (native — no WSL2 required)

Windows 10/11 x64 runs **natively**. You do not need WSL2, a Linux distro,
system Python, Node.js, administrator rights, or a reboot.

### Option A — official PowerShell installer (recommended for managed installs)

`deploy/install.ps1` installs or upgrades AiDog per-user (default
`%LOCALAPPDATA%\Programs\AiDog`), preserves `state/`, `profiles/`, `data/`,
`secrets.env`, `web/settings.json` and `*.local`, creates a Start Menu
shortcut, and verifies the bundled console:

```powershell
# From a source checkout (or download the pinned script from the release tag):
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Version 0.5.207

# AiBOX-style offline/cached install with a pinned archive hash:
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install.ps1 `
  -Version 0.5.207 -ZipPath "$env:USERPROFILE\.aibox\cache\downloads\<sha256>.zip" -Sha256 <sha256>

# Verify an existing install without changing anything:
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Check
```

The script writes only inside your user profile and the install folder, never
requests elevation, never calls WSL, and exits with `0` on success. It uses the
bundled `runtime\python.exe launch.py --check --no-browser` as its verify
step (`-NoVerify` skips it; `-NoShortcut` skips the shortcut; `-Launch` starts
the console afterwards).

### Option B — portable folder (zero installation)

1. Download `aidog-portable-windows.zip` from the
   [GitHub Releases page](https://github.com/AiDog-im/AiDog/releases).
2. Unzip it anywhere and double-click **`Start AiDog.cmd`**.
3. The embedded Python runtime starts the console on a free loopback port and
   opens your browser; everything (`state/`, settings, logs) stays inside that
   folder.

### Option C — native desktop window

Download `aidog-desktop-<version>-win-x64.exe` from the same release page. On
first launch it can download the product folder for you; afterwards it
discovers the local install, starts that folder's console, chat service and
watchdog natively, shows the HUD/tray, and offers in-app updates. This gives the
same one-click native client experience as other desktop agents.

### Verify

```powershell
# From inside the installed folder:
.\runtime\python.exe launch.py --check --no-browser
# Or with the installer:
powershell -NoProfile -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Check
```

Expected output includes `check: ok` (or `AIDOG_INSTALL_CHECK ok=true`) and the
installed version. Then open the console URL; the first checklist is
**connect a model → send one message in Chat → (optional) add a bot channel**.

### Honest notes

- The Windows binaries are **unsigned**; SmartScreen may show “unknown
  publisher” (More info → Run anyway).
- If port `19167` is reserved by Windows, the console automatically tries the
  next free loopback port and logs the fallback; it never silently changes
  `web/port.local`.
- **WSL2 is optional**: only Linux-style development on Windows uses it, never
  the native product.
- Full local voice/STT works with the bundled voice runtime; a one-click
  SenseVoice model download is available in settings.

Once any route above has the console up, the first thing to do is the
console's own first-run checklist (Model reachable -> first reply in Chat ->
a bot on your phone). The same four closing lines every install path prints:

```
console:   http://127.0.0.1:19167
first:     open the console and send one message in Chat
bot:       Settings -> Telegram (token + allowlist) — or run:  aidog setup
status:    aidog setup --check
```

## macOS

**Verified end to end on macOS 26 (arm64), 2026-11-12** — console healthy,
channel-only service polling, model turns completing. The native portable folder and source runtime are pure Python, so a Mac runs it like Linux; what a Mac usually
lacks out of the box is a **Python 3.10+** (Apple's stock `python3` is
3.9) and **tmux**, and Homebrew may be unavailable (new OS, no sudo). Use
Miniconda instead — it lives entirely inside your home directory:

```bash
# 1. Miniconda (any Python 3.10+ is fine; the installer ships a current one)
curl -fsSL https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/Miniconda3-latest-MacOSX-arm64.sh -o /tmp/miniconda.sh
bash /tmp/miniconda.sh -b -p ~/miniconda3
export PATH="$HOME/miniconda3/bin:$PATH"

# 2. tmux from conda-forge — no sudo, no Homebrew
conda install -y -c conda-forge tmux

# 3. source archive: GitHub's git endpoint can be blocked while its CDN is not
curl -L -o ~/aidog.zip "https://codeload.github.com/AiDog-im/AiDog/zip/refs/heads/main"
cd ~ && unzip -q aidog.zip && mv AiDog-main AiDog

# 4. the same one-command install as everywhere else
cd ~/AiDog && (
  bash deploy/install.sh
  install_status=$?
  case "$install_status" in
    0|2) ./aidog setup ;;
    *) exit "$install_status" ;;
  esac
)
```

What matters on a Mac:

- **Check `python3 --version` (>= 3.10) and `tmux -V` before step 4** —
  preflight stops on anything older and names the exact reason.
- **channel-only installs work here too**: leave `MYCORE_TG_TOKEN` and
  `AIDOG_TG_ALLOWED_USERS` empty and enable at least one non-TG channel
  (Feishu, …) — [channels.md §10](features/channels.md). No patch needed
  since 0.5.85.
- **An inherited dead proxy** (a shell exporting a broken `HTTP_PROXY`)
  makes every local probe fail — write an empty `deploy/proxy.local` to
  force direct connections, or unset those variables.
- **Feishu inbound** needs `channels.feishu.chat_ids` (the chats to poll)
  and `allow` (human `ou_...` open_ids). Empty `chat_ids` polls nothing
  and the channel row now says so; an entry starting with `cli_` — the
  bot's own app id — is refused at save time, because it would make the
  bot answer itself forever.

## iOS / Android (phone access)

There is no cloud console by design — the server binds loopback-only on
your machine. From a phone you get the two supported faces:

- **A chat channel** (the Telegram bot, or any of the nine adapters —
  Feishu, DingTalk, WeChat, …): full assistant conversation, no tunnel
  needed.
- **The web console over an SSH tunnel you control**, for example
  `ssh -L 19167:127.0.0.1:19167 <your-machine>`, then open
  `http://127.0.0.1:19167` on the phone and add it to the home screen (the
  console is a PWA; over plain http the browser may not offer the install).

The full recipe — the three shapes of tunnel, the HTTPS condition for the
install prompt, where the access token comes from and the five common snags —
is [docs/features/mobile_pwa.md](features/mobile_pwa.md). It records the
ruling this product made: **a tunnel the user runs, never a relay**.

## What the installer does

1. **Preflight** — Python 3.10+, tmux (bootstrapped user-space when missing, no admin rights), port sanity (`:19167` free or already ours).
2. **Provisions machine-local files, only when missing** (all gitignored):
   | File | From template | Purpose |
   |---|---|---|
   | `secrets.env` | `secrets.env.example` | credentials — the only credential store (mode 0600) |
   | `web/settings.json` | `web/settings.example.json` | console settings incl. model endpoint |
   | `deploy/watchdog.mycore.local` | `deploy/watchdog.mycore.example.json` | watchdog targets/alerts |
   | `deploy/watchdog.local` | `deploy/watchdog.local.example` | alert chat id |

   `deploy/memory_sources.local` is intentionally **not** created — its
   template ships placeholder paths; the memory chain uses its documented
   defaults when the file is absent.
3. **Installs the `aidog` command** (`deploy/install_cli.sh`, idempotent).
4. **Boots the runtime** — web console, chat service (fail-closed until
   provisioned), watchdog.
5. **Verifies** — console health, service readiness, model endpoint, empty
   credential slot names, and `deploy/aidog_doctor.py` (run with a bare exit
   code, never through a pipe).

## Credential slots

`secrets.env` is the **only** place values live. Logs, docs, screenshots and
chat output reference slot names and counts only — never values.

**Required** (the installer keeps reporting `pending` until these are set):

| Slot | Needed for | Where to get it |
|---|---|---|
| `WEB_TOKEN` | console write operations | any long random string you invent |
| `MYCORE_TG_TOKEN` | Telegram chat service | @BotFather token (`123456:ABC-...`) |
| `AIDOG_TG_ALLOWED_USERS` | who may talk to the bot (fail-closed when empty) | your Telegram numeric user id (comma-separated for several) |

**Recommended** (features degrade without them — never block `READY`):

| Slot | Missing means |
|---|---|
| `MODEL_API_KEY` | no key needed if your model endpoint is open (the default local gateway is) — set it only when your provider requires one |
| `AIDOG_GH_PAT` | optional — `aidog update` reads the public repo anonymously (a PAT only raises GitHub API rate limits) |

Format rule: **one `KEY=value` per line, no trailing comment on the value
line** — tooling treats a value as present only when it is the sole content
after `=`. Put comments on the line above.

Legacy slots (`GITHUB_PAT`, `TG_BOT_TOKEN`, `MODEL_BASE_URL`, `LEGACY_*`) are
documented inside the template and can stay empty.

## Model backend

The console and service default to `http://127.0.0.1:3460/v1`
(`web/settings.json` → `mycore.base_url`, model `mimo-v2.6-flash`). Point it at
**any OpenAI-compatible endpoint** you run or subscribe to:

```jsonc
// web/settings.json
"mycore": { "base_url": "http://127.0.0.1:3460/v1", "model": "your-model-name" }
```

If nothing listens there, the installer reports the endpoint as unreachable
and exits `2` — that is an honest "no brain configured yet", not a crash.

## After install

| Task | Command |
|---|---|
| Re-verify any time | `aidog setup --check` (read-only) or `aidog setup --yes` (boot + verify) |
| Health report | `python3 deploy/aidog_doctor.py` (exit 0 = no FAIL) |
| Stop / start runtime | `aidog stop` / `aidog start` (or `aidog status`; same script: `deploy/boot_services.sh`) — `start` is idempotent and self-checks the console, recycling a dead session or reporting a foreign port holder (never kills it) |
| Check for a new version | `python3 deploy/aidog_update.py check` (console shows an upgrade banner too) |
| Apply an update | `python3 deploy/aidog_update.py apply` (refuses with uncommitted changes, by design) |
| Talk to your bot | Telegram: send `/start` to your bot, then chat |

### Two consoles, two ports — and why `start` refuses to recycle the wrong one

The console port is a machine-local setting with one default: `AIDOG_WEB_PORT`
in this shell's environment > `web/port.local` (the Settings card's pin) >
`19167`. A console that a **script or test kit** starts for itself
(`AIDOG_WEB_PORT=<random> python3 web/server.py`) is a different console from
the one in the `aidog_web` tmux session: the session's shell never inherits
that variable, so the session's console keeps serving on its own port.

Since v0.5.126 `deploy/boot_services.sh` tells them apart. When the port this
shell resolved has nobody listening **and** a console answers on the session's
own port (`web/port.local`, else `19167`), `start` / `aidog start` says so and
leaves the session alone:

```
[..] aidog_web: the session console is UP on 19167; nothing listens on 45999
    (this shell's override) - NOT recycling the shared session
✅ web console :19167: up (this shell resolved :45999)
```

Before that guard, any process that ran `boot_services.sh` with its own port
(an isolated E2E kit's own restart path, a profile console, a curious shell)
recycled the healthy production session — that is what produced the
2026-12-07 01:57 console bounces and the watchdog's `console is DOWN` alert.
If you deliberately run the whole stack on a non-default port, pin it in
`web/port.local` (Settings → Console → port) — the pin is exactly what makes
the two consoles distinguishable.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `port 19167 is used by another service` | stop the foreign process or run with `AIDOG_WEB_PORT=<free port>` |
| `tmux not found` | `install.sh` bootstraps a user-space tmux automatically (no admin); if that fails (no network/apt): Linux: `sudo apt-get install tmux` · macOS: `conda install -y -c conda-forge tmux` |
| `git clone` hangs / `curl github.com` times out | the git endpoint can be blocked while GitHub's CDN is not — fetch the archive instead: `curl -L -o aidog.zip "https://codeload.github.com/AiDog-im/AiDog/zip/refs/heads/main"` (see [macOS](#macos) step 3) |
| local probes fail although the network works | an inherited `HTTP(S)_PROXY` may be dead — write an empty `deploy/proxy.local` (forces direct) or unset the variables |
| chat service stays `PENDING` | fill `MYCORE_TG_TOKEN` + `AIDOG_TG_ALLOWED_USERS`, re-run `aidog setup` |
| model endpoint unreachable | set `mycore.base_url` to a live OpenAI-compatible endpoint |
| Telegram messages not arriving after reboot | direct egress can be blocked — the runtime connects directly unless a proxy is configured (no proxy is assumed by default); set `HTTPS_PROXY` in the environment or pin a URL in `deploy/proxy.local`, then restart the services |
| update check fails | fill `AIDOG_GH_PAT` (the legacy `GITHUB_PAT` slot is fallback only) |
| doctor WARN after editing files | doctor wants a clean worktree: commit first (`0 WARN` baseline) |

## Uninstall

Stop the runtime and delete the checkout — machine-local state lives beside
the code (`secrets.env`, `web/settings.json`, `deploy/*.local`, `data/`), so
removing the directory removes everything:

```bash
bash deploy/boot_services.sh stop
rm -rf <checkout> ~/.local/bin/aidog
```

> Free forever — no account, no subscription, no paid tier, ever.
