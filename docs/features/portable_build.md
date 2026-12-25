# Portable ("green") build

Status: shipped in v0.5.132; first-run hand-off added in v0.5.133. Owner
decree 2026-12-07: the product must be usable as **one folder you unzip and
double-click**, with no installer, no administrator rights and no paid signing,
on Windows and macOS — the same promise AIBOX makes, but with the product
itself inside the folder.

## 1. What the folder is

```
AiDog/
  Start AiDog.cmd        Windows   -> runtime\python.exe  launch.py
  Start AiDog.command    macOS     -> runtime/bin/python3 launch.py
  start-aidog.sh         Linux     -> runtime/bin/python3 launch.py
  launch.py              the launcher (stdlib only)
  VERSION  release.json  README-PORTABLE.txt
  web/  mycore/  lib/  overlay/  deploy/
  runtime/               bundled interpreter (optional but shipped in CI)
  state/  profiles/      created on first run; nothing leaves the folder
```

`launch.py` exports the seams the product already honours — `AIDOG_MC_STATE`,
`AIDOG_PROFILES_DIR`, `AIDOG_WEB_PORT` — so a portable install writes only
inside its own directory. It picks a free loopback port (19167 belongs to a
developer install), starts `web/server.py`, waits for `/api/health`, prints the
URL and opens the browser; closing the window stops the console. There is no
tmux, no daemon, no service, no network beyond loopback.

`--check` is the CI/acceptance shape: start, prove `/api/health` answers with
**this folder's** `VERSION`, exit 0. That is what the build gate runs.

### 1.1 First run lands on the one real step (v0.5.133)

A brand-new folder used to open on an Overview that had nothing configured —
honest, but a dead end for the person the green build exists for. The launcher
now prints `wizard: on|off` and, when this folder has **never been opened**,
asks the console's own `GET /api/setup` (loopback read, no auth) and appends
`?firstrun=1` to the URL it opens. The console decides the rest, on real
state, never on a guess:

| `GET /api/setup` | What opens |
|---|---|
| not ready | **Settings** with the hand-off strip (`#frStrip`): one sentence, `SHOW ME THE MODEL CARD` (reveals the Model card and puts the caret in the endpoint field through the existing `actFix` path) and an escape that returns to Overview |
| ready | untouched — the folder is already configured, so the hand-off would be a lie |
| unreadable / absent | untouched — the Overview, its normal face |

The strip reuses the existing activation machinery: the same `GET /api/setup`
read, the same deep-link helper, the same one-click presets. There is no second
wizard state machine, and nothing is written until the person presses SAVE.
The hand-off is **strictly once per folder**: `state/firstrun` is written before
the browser opens, stays inside the folder, and a second start opens the plain
URL even if that person still has not added a model. `--check` keeps its
headless meaning (it reports the same `wizard:` line and never opens a
browser).

### 1.2 The console key (v0.5.148)

The folder has no installer, so nothing ever minted `WEB_TOKEN` — and every
write route (settings, approvals, restarts, credentials) is behind it. Until
v0.5.148 the green build landed on "press SAVE", and SAVE answered
`token required` because the browser had no token to send: the product was a
read-only console with no in-product way out (the Access card's recovery
command needs an `aidog` CLI this folder does not carry).

Now the console mints its own key:

| Piece | Contract |
|---|---|
| `POST /api/setup/token` | mints `secrets.token_urlsafe(32)` and writes it through the existing atomic 0600 slot writer (creates `secrets.env`, preserves every other line, E2-aware). **Only while the slot is empty** — this is first-run bootstrap, never a reset. Already set → 409; locked store → 503; the route requires `Content-Type: application/json`, which forces a CORS preflight so a page on another origin cannot blind-fire it |
| `GET /api/setup` | gains `can_create_token` (slot empty **and** store readable); the value never appears in this read |
| Settings → Access | shows `CREATE MY KEY` only when that flag is true; one click writes the file, stores the token in this browser's `localStorage`, and unlocks every write face |
| `#frStrip` | leads with the key step when the slot is empty (CREATE is the primary action, the model step becomes secondary); after the click the strip switches to the model step on its own |

Honest boundaries: the token crosses the wire once (the browser must store it)
and never reaches stderr, logs or `/api/secrets` (the slot stays
presence-only there); rotation stays a file act in `secrets.env`, so a local
process cannot silently rotate the owner's key.

## 2. What ships in the bundle (and what must not)

Bundled: the console, the body layer (`overlay/`), the runtime seams
(`lib/`), the kernel (`mycore/`), the operator CLI helpers in `deploy/`, and
the launchers.

Deliberately **never** bundled — the build refuses to copy them:

| Pattern | Why |
|---|---|
| `*.local`, `*.local.state.json` | machine-local settings carry this host's paths and hostnames |
| `web/settings.json`, `web/.state.json`, `web/port.json` | the console's own state: language, endpoints, budgets, channel rows. Gitignored for the same reason — a build run on a *configured* machine would otherwise hand this host's console to every downloader (v0.5.149 closed exactly that: a locally built folder came up in the maintainer's language, on the maintainer's endpoints). The console recreates them from `web/settings.example.json` on first run |
| `export_public.py`, `check_publish.py`, `pre_release_audit.py`, `publish_transform.json` | release tooling, not the product |
| `deploy/ckx`, `deploy/bridge`, `deploy/d1_migrations`, `deploy/githooks` | maintainer/Cloudflare pieces |
| `__pycache__`, `*.pyc`, `*.log`, `.git`, `data/`, `tmp/` | build noise and state |

`tests/portable_build.py` proves all of that (37 checks) plus the boot, the
version match, the first-run hand-off and marker, and that state lands inside
the folder.

**Language (v0.5.149)**: a clean folder starts in English — the same language
as `README-PORTABLE.txt` — and the console's header button switches it (the
choice is stored in `web/settings.json` *inside* the folder). The README says
so in one line instead of pretending a printed file can follow the reader.

## 3. Where the runtime comes from

| OS | Runtime | Notes |
|---|---|---|
| Windows | python.org **embeddable** zip (`python-3.12.8-embed-amd64.zip`) | the product is stdlib-only, so the embeddable distribution is enough; no pip, no site-packages |
| macOS arm64 | python-build-standalone `cpython-3.12.8+20241206-aarch64-apple-darwin-install_only` | Apple Silicon |
| macOS x64 | python-build-standalone `cpython-3.12.8+20241206-x86_64-apple-darwin-install_only` | Intel Macs (car HUB-12): an arm64 folder installs there and then refuses to launch, so this is a separate artifact, never a Rosetta bet |
| Linux | python-build-standalone (`install_only`, x86_64) | same shape as macOS |

Without `--runtime` the build still produces a folder: it then uses whatever
`python3` the machine has, which is honest but **not** "green" — the CI build
always bundles.

## 4. Distribution

`.github/workflows/portable-build.yml` builds all three folders on a hosted
runner, runs the gate against each, and uploads them as workflow artifacts. A
tag push alone only builds, so nothing is published by accident.

**Released asset names** (the release is where the names are decided, so the
window can find them without a directory listing):

| Machine | Asset | Size (0.5.172) |
|---|---|---|
| Windows x64 | `aidog-portable-windows.zip` | ~82 MB with voice runtime (embedded Python; no WSL2, no admin) |
| macOS Apple Silicon | `aidog-portable-macos.zip` | 20 MB |
| macOS Intel | `aidog-portable-macos-x64.zip` | 20 MB |
| Linux x64 | `aidog-portable-linux.zip` | 131 MB |

Those four names are the contract `desktop/fetch.js` `assetFor(platform, arch)`
reads: the window downloads its own machine's build from
`releases/latest/download/<asset>`, so a new release needs no client change.

**The same four names are the contract of the person-facing page**
(`site/download.html`, car HUB-14): it is the page the desktop window's "open the
download page" button lands on, and the page a person who does not want the
one-click route reads to pick a file by hand. It used to **404**, which made
that button a dead end for exactly the person whose one-click install had just
failed. The page lists the four portable assets with sizes and a
`releases/latest/download/<asset>` link each, plus the three window files (whose
names carry the release number, so they link to the release page), says which
machine gets which file (Apple menu → About This Mac → “Chip: Apple M…” or
“Processor: Intel”; Windows needs no choice), and states the honest notes
(nothing installed, permanently free, no key to buy, and what to do when a
network blocks `github.com`). The portable gate **+5** legs hold it: the page
exists and links every shipped asset, it mentions no file this project never
builds, every site page's nav reaches it, and it is in `sitemap.xml`.
`deploy_site.sh` verifies `/download` returns 200 with those four links after a
deploy. The fifth leg guards the other half of the same dead end: the home
page's `#start` section used to open with `git clone` and a third-party
installer and never mentioned the folder, so the easiest route in was the one
route the front page did not offer — the gate now demands the folder card exist
**before** the manual steps.
A build's folder name comes from `--name` (default `<os>-<arch>`), and the CI
matrix now passes the released name, so an artifact cannot drift from the
download it becomes. The public release lives in a different repository, so the
private repo's own token cannot write it: the workflow's `attach` job uses an
optional `AIDOG_PUBLIC_PAT` secret and otherwise skips honestly, leaving the
zips as artifacts. Publishing binaries stays an owner decision.

Nothing is code-signed: Windows shows the ordinary SmartScreen "more info →
run anyway" for an unsigned zip, and macOS needs right-click → Open (or
`xattr -dr com.apple.quarantine <folder>`) once. A paid Apple Developer ID /
Windows certificate is the only thing that would change that; the product
itself is free and stays free.

## 4b. A folder is not a worktree: updating it honestly

`aidog_update.py apply` does one thing — a git fast-forward — so in a folder it
could only ever print `fatal: not a git repository`. That is the wrong answer
for the person a portable folder exists for: it names a tool they never
installed and offers no next step. The console banner had the same defect from
the other side, saying "UPDATE AVAILABLE" and offering APPLY.

Both now know the difference, from one fact: does this folder have a git
history? `has_git()` answers it (a `.git` directory, or a working `git
rev-parse`), `/api/version` carries the answer as `self_update`, and:

- **folder** → `apply` exits 2 with a sentence naming the download page and the
  two places that travel (`state/` for memory and settings, `secrets.env` for
  keys), promising the refusal changed nothing; the banner says
  `v<x> is out — this folder cannot fast-forward` only in the low-level CLI;
the UI offers the same one-click `UPDATE NOW` (stage + activate + restart);
- **git checkout** → unchanged: the banner offers the APPLY that can finish.

The rule behind the wording: a refusal must name the move that works. A control
that cannot finish spends the click and teaches "the product is broken".

## 4c. The folder prepares its own replacement

Car HUB-16 made the refusal honest; car HUB-17 makes it short. A person who
sees "this folder cannot update itself" is still being asked to download, unzip,
find `state/`, find `secrets.env`, and move both — which is the chore that ends
the update habit.

So a folder has one button, and it does the whole thing:

- **`aidog_update.py stage`** picks the published folder for THIS platform and
  architecture (`aidog-portable-{macos,macos-x64,windows,linux}.zip` — the same
  four names the window and the download page use), fetches it by the window's
  two roads, checks `PK`, unpacks into a work directory **beside** the target so
  the move is one `rename`, names the result `<current folder>-v<version>`, and
  carries `state/` (memory, sessions, settings), `secrets.env` (keys) and root
  `*.local` files into it.
- **It never touches the folder it ran from** — no move, no delete, no in-place
  edit; it only records `data/update_staged.json` so the console can say where
  the new folder is. A destination that already exists is refused, never merged.
- **A git checkout gets the opposite answer**: `stage` sends it to `apply`,
  because a worktree is the shape `apply` can actually move.
- **The console and window** both turn that into one click: `UPDATE NOW` →
  `POST /api/update/stage` → 202 (a 131 MB download is not a request) → the
  banner polls `/api/version` with live progress, and when `staged.version`
  matches it automatically calls `POST /api/update/activate`; the console
  restarts on the same port and the page reports 100% applied. The Desktop
  window then also self-updates its Electron shell (macOS/Windows) and
  relaunches. No manual folder path, unzip or restart is required.

**Two facts, two files, never cached** (car HUB-17b): the run writes its
verdict to `data/update_stage.json` (`running` → `done` | `failed`), the accepted
destination to `data/update_staged.json`. The console reads both and attaches
them to *every* `/api/version` answer — inside the five-minute cache too, because
they are live facts. Both halves of that were real bugs on a real machine: with
the facts cached, the button looked dead for the whole download; with one file,
a failure could not be reported before a folder existed.

**How far along, in numbers that are true** (car HUB-20): a 20 MB stage took
six minutes on a real Mac, so "preparing the new folder — this can take a few
minutes" was a long silence. The child now streams the body through
`_stream()` and writes `bytes` (and `total` when the server declared a
`Content-Length`) into the same `update_stage.json`, **one write per whole
percent** — a file per 256 KB chunk would be a writer nobody needs. The banner
reads those two numbers on its existing three-second poll and says one of
three things, never a fourth:

| what is known | what the line says |
|---|---|
| bytes and a size | `downloading the update — 5.0 of 20.0 MB (25%)` |
| bytes, no size | `downloading the update — 5.0 MB so far; this release does not say how big it is.` |
| nothing measured | the original sentence (this can take a few minutes) |

`None` is not `0`: a percentage needs a denominator, so a release that declares
no size gets bytes, and a stage that reported nothing gets the sentence rather
than a fake 0%. The server refuses a non-integer by name (`"5242880"` and `true`
are not byte counts), and a progress watcher that raises cannot kill the
download — the stream still finishes.

**One honest limit of a self-updating folder**: the button lives in the
folder's own code, so it exists from 0.5.178 onward. A folder running 0.5.177
gets the honest sentence and the download link only — the hop *into* 0.5.178 is
the last manual one, and every update after it is one click. This is not a
defect to fix later; it is what "the product you already have does the work"
means on the first hop.

One silence had to be fixed first: a portable folder has no `origin` remote, and
the version read used to raise `no origin remote configured` there — so a folder
install was never told a release existed at all. With no remote it now reads the
product's own release repository, the same fallback a 404 from origin already
used.

## 5. Gates

| Suite | Result |
|---|---|
| `python3 tests/portable_build.py` | **70/70** (build, boot, version, isolation, exclusions, launcher text, first-run hand-off + once-per-folder marker; car T-1 +8 — the folder really has no `secrets.env`, the empty slot offers the key, a non-JSON POST cannot mint, the mint writes ONE 0600 token, the next read calls it set and never echoes it, a second mint is refused, the minted key unlocks a real settings write, the token never reaches the log; car U-1 +5 — no `web/settings.json` / `.state.json` / `port.json` in the folder, the example settings ship instead, and the README names the language switch; car HUB-16 +4 — the assembled folder is asked to update ITSELF: `deploy/aidog_update.py apply` exits **2**, the sentence names the download page and never mentions git, names `state/` and `secrets.env` as the two places that are the person's, and promises nothing was changed; car HUB-17 +7 — the folder prepares its OWN replacement: the new folder lands beside it one version ahead, `state/` travels while product bytes come fresh, the running folder keeps its version and only records where the new one is, no half-downloaded leftovers remain, a second stage refuses instead of merging, and a git checkout is told to use `apply`; car HUB-17b +1 — a finished run reports its verdict) |
| CI `Portable builds (green)` | macOS + Windows + Linux folders build and pass their own `--check` |
| the rest of the gate table | unchanged (the bundle adds no runtime code to the console) |

## 6. Known limits (honest)

- The console key is created **once**, from the UI, and then lives in
  `secrets.env` inside the folder. There is no in-product reset: a lost key is
  recovered with `python3 deploy/aidog_secrets.py shell-env --bare WEB_TOKEN` in that
  folder (works on the plain file and on an E2-encrypted store), and rotation
  is editing that file. That is deliberate — a loopback "reset" button would
  let any local process lock the owner out.
- The portable folder runs the **console**. The Telegram bot and the scheduled
  legs are operator surfaces and still use `deploy/boot_services.sh` (tmux);
  a portable folder can start them, but tmux is not bundled.
- **A portable TG bot is deliberately NOT shipped** (owner-delegated ruling,
  2026-12-09): the portable contract is "double-click, nothing installed,
  nothing resident". A bot is a resident process with a credential and a
  service lifetime — bundling one would break that contract for everyone to
  serve the few who want both. Standard install gives you the bot; a portable
  folder gives you the console. They are different promises, not a gap.
- Portable folders now offer one-click `UPDATE NOW` (stage + activate in place, preserving `state/`, `profiles/`, `data/`, `secrets.env`, `web/settings.json`); the low-level `aidog update` CLI still needs git. Updated by
  replacing it (keep `state/` and `profiles/` and the next version finds them).
- The desktop HUD shell is a separate optional download
  (`docs/features/desktop_client.md`).
