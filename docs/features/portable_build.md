# Portable ("green") build

Status: shipped in v0.5.132. Owner decree 2026-12-07: the product must be
usable as **one folder you unzip and double-click**, with no installer, no
administrator rights and no paid signing, on Windows and macOS — the same
promise AIBOX makes, but with the product itself inside the folder.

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

## 2. What ships in the bundle (and what must not)

Bundled: the console, the body layer (`overlay/`), the runtime seams
(`lib/`), the kernel (`mycore/`), the operator CLI helpers in `deploy/`, and
the launchers.

Deliberately **never** bundled — the build refuses to copy them:

| Pattern | Why |
|---|---|
| `*.local`, `*.local.state.json` | machine-local settings carry this host's paths and hostnames |
| `export_public.py`, `check_publish.py`, `pre_release_audit.py`, `publish_transform.json` | release tooling, not the product |
| `deploy/ckx`, `deploy/bridge`, `deploy/d1_migrations`, `deploy/githooks` | maintainer/Cloudflare pieces |
| `__pycache__`, `*.pyc`, `*.log`, `.git`, `data/`, `tmp/` | build noise and state |

`tests/portable_build.py` proves all of that (21 checks) plus the boot, the
version match and that state lands inside the folder.

## 3. Where the runtime comes from

| OS | Runtime | Notes |
|---|---|---|
| Windows | python.org **embeddable** zip (`python-3.12.8-embed-amd64.zip`) | the product is stdlib-only, so the embeddable distribution is enough; no pip, no site-packages |
| macOS | python-build-standalone (`install_only`, arm64 on current runners) | an Intel Mac builds from source (`npm run pack:mac` is the shell, `python3 deploy/portable/build.py` the folder) |
| Linux | python-build-standalone (`install_only`, x86_64) | same shape as macOS |

Without `--runtime` the build still produces a folder: it then uses whatever
`python3` the machine has, which is honest but **not** "green" — the CI build
always bundles.

## 4. Distribution

`.github/workflows/portable-build.yml` builds all three folders on a hosted
runner, runs the gate against each, and uploads them as workflow artifacts. A
human naming a release tag (`workflow_dispatch` → `attach_tag`) attaches the
zips to that GitHub Release; a tag push alone only builds, so nothing is
published by accident. Publishing binaries is an owner decision, and the
checksums are visible in the release asset list.

Nothing is code-signed: Windows shows the ordinary SmartScreen "more info →
run anyway" for an unsigned zip, and macOS needs right-click → Open (or
`xattr -dr com.apple.quarantine <folder>`) once. A paid Apple Developer ID /
Windows certificate is the only thing that would change that; the product
itself is free and stays free.

## 5. Gates

| Suite | Result |
|---|---|
| `python3 tests/portable_build.py` | **21/21** (build, boot, version, isolation, exclusions, launcher text) |
| CI `Portable builds (green)` | macOS + Windows + Linux folders build and pass their own `--check` |
| the rest of the gate table | unchanged (the bundle adds no runtime code to the console) |

## 6. Known limits (honest)

- The portable folder runs the **console**. The Telegram bot and the scheduled
  legs are operator surfaces and still use `deploy/boot_services.sh` (tmux);
  a portable folder can start them, but tmux is not bundled.
- No auto-update: `aidog update` needs git. A portable folder is updated by
  replacing it (keep `state/` and `profiles/` and the next version finds them).
- The desktop HUD shell is a separate optional download
  (`docs/features/desktop_client.md`).
