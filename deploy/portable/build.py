#!/usr/bin/env python3
"""Assemble a portable ("green") AiDog folder: unzip, double-click, done.

Owner decree 2026-12-07: no installer, no administrator rights, no paid
signing — the product lives entirely inside one folder on Windows and macOS.

The folder this builds:

    AiDog/
      VERSION  release.json  README-PORTABLE.txt
      Start AiDog.cmd        (Windows)      -> runtime\\python.exe launch.py
      Start AiDog.command    (macOS)        -> runtime/bin/python3 launch.py
      start-aidog.sh         (Linux)
      launch.py  web/  mycore/  lib/  overlay/  deploy/
      runtime/               (bundled interpreter, dropped in by --runtime)
      state/  profiles/      (created on first run; nothing leaves the folder)

`--runtime DIR` copies a prepared interpreter (python.org embeddable on
Windows, python-build-standalone elsewhere). Without it the folder still
starts on any machine that already has Python 3.9+ — a smaller, honest shape —
and the README says exactly that.

Run from the repo root:  python3 deploy/portable/build.py --runtime /tmp/rt
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT_ROOT = REPO / "dist" / "portable"

# Everything the console actually reads at run time. Tests, docs sources,
# .git, data/, tmp/ and the publish tooling stay out: a portable folder is a
# product, not a checkout.
# `desktop/app` is the everyday window (`GET /app`), served by the same
# loopback console — it travels, the Electron shell around it does not (a
# portable folder is the console, not an installer).
INCLUDE_DIRS = ("mycore", "lib", "web", "overlay", "deploy", "desktop/app")
INCLUDE_FILES = ("VERSION", "release.json")
# deploy/ carries operator scripts we do not need in the folder; keeping them
# would only invite confusion ("why is there a Cloudflare deploy here?").
DROP_FROM_DEPLOY = ("ckx", "d1_migrations", "bridge", "githooks", "__pycache__",
                    # publish/CI tooling is the maintainer's, not the user's
                    "export_public.py", "check_publish.py", "pre_release_audit.py",
                    "publish_manifest.json", "deploy_site.sh", "deploy_site_cf.py",
                    "portable")


# Machine-local / maintainer-only files that must never leave this tree:
# `*.local` carries this host's paths and hostnames, and the publish transform
# is release tooling. A portable folder is a product, so it ships none of them.
SKIP_NAMES = ("__pycache__",)
SKIP_SUFFIXES = (".pyc", ".log", ".local")
# Machine state, not product bytes: these live in `web/` and are gitignored on
# purpose, so a build run on a CONFIGURED machine would otherwise ship this
# host's language, endpoints, budgets and channel rows to every downloader
# (car U-1/G4: a locally built folder came up in the maintainer's language
# with the maintainer's endpoints). The console recreates them on first run
# from `settings.example.json`.
SKIP_EXACT = ("publish_transform.json", "settings.json", ".state.json",
              "port.json", "port.local")


def _skip(item: Path) -> bool:
    name = item.name
    if name in SKIP_NAMES or name in SKIP_EXACT:
        return True
    if name.endswith(".local") or name.endswith(".local.state.json"):
        return True
    return item.suffix in SKIP_SUFFIXES


def _copy_tree(src: Path, dst: Path) -> None:
    # the destination may not exist yet (a bundled runtime is copied into
    # runtime/, which the build creates here) — Windows raises WinError 3 on
    # the first copy2 otherwise
    dst.mkdir(parents=True, exist_ok=True)
    for item in sorted(src.iterdir()):
        if _skip(item):
            continue
        target = dst / item.name
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            _copy_tree(item, target)
        elif item.is_file():
            shutil.copy2(item, target)


def _write_launchers(base: Path) -> None:
    (base / "Start AiDog.cmd").write_text(
        "@echo off\r\n"
        "setlocal\r\n"
        "cd /d \"%~dp0\"\r\n"
        "if exist \"runtime\\python.exe\" (\r\n"
        "  \"runtime\\python.exe\" launch.py %*\r\n"
        ") else (\r\n"
        "  py -3 launch.py %* || python launch.py %*\r\n"
        ")\r\n"
        "pause\r\n", encoding="utf-8")
    (base / "Start AiDog.command").write_text(
        "#!/bin/sh\n"
        "cd \"$(dirname \"$0\")\" || exit 1\n"
        "if [ -x runtime/bin/python3 ]; then\n"
        "  exec runtime/bin/python3 launch.py \"$@\"\n"
        "else\n"
        "  exec python3 launch.py \"$@\"\n"
        "fi\n", encoding="utf-8")
    (base / "start-aidog.sh").write_text(
        "#!/bin/sh\n"
        "cd \"$(dirname \"$0\")\" || exit 1\n"
        "if [ -x runtime/bin/python3 ]; then\n"
        "  exec runtime/bin/python3 launch.py \"$@\"\n"
        "else\n"
        "  exec python3 launch.py \"$@\"\n"
        "fi\n", encoding="utf-8")
    for name in ("Start AiDog.command", "start-aidog.sh"):
        p = base / name
        p.chmod(p.stat().st_mode | 0o111)


README = """I'm AiDog — portable build {version}
========================================

No installer, no administrator rights, no account. Everything this folder
needs is inside it; everything it writes stays inside it (`state/`,
`profiles/`).

Start it
--------
  Windows      double-click "Start AiDog.cmd"
  macOS        double-click "Start AiDog.command"
               (first time: right-click -> Open, if macOS asks for a
                confirmation — the launcher is a plain shell script)
  Linux        ./start-aidog.sh

Your browser opens on http://127.0.0.1:<port>/ — the console. Close the
window (or press Ctrl+C) to stop it.

The console speaks English and Chinese: the EN / \u4e2d button in its header
switches, and it remembers the choice. This file is English because a printed
README cannot follow the reader's language; the product can.

First five minutes
------------------
  1. The console opens on Settings -> Access: press CREATE MY KEY once.
     It writes a random console token into secrets.env inside this folder
     and unlocks this browser. (Later, to rotate it, edit that file and
     paste the new value in the same card.)
  2. Settings -> Model: paste a model API key, or click a preset — a local
     server (Ollama, LM Studio, the keyless gateway) needs no key.
  3. Chat: say hello. That is the whole product.
  4. Settings -> Bot & Service: optional Telegram bot.
  5. Help: every command, and the documentation links.

What is (and is not) bundled
----------------------------
  * The Python runtime in `runtime/` is the portable interpreter
    (python.org embeddable on Windows, python-build-standalone elsewhere).
  * No model weights, no API keys, no telemetry, no auto-updates.
  * The desktop HUD shell is a separate optional download; the console this
    folder starts is the same product in a browser tab.

Moving or copying this folder is safe: keep `state/` and `profiles/` with it
and everything comes along. Delete it and nothing is left behind.
"""


def build(runtime: Path | None, name: str, out_dir: Path) -> Path:
    base = out_dir / name
    if base.exists():
        shutil.rmtree(base)
    base.mkdir(parents=True)
    for d in INCLUDE_DIRS:
        src = REPO / d
        if not src.is_dir():
            continue
        target = base / d
        target.mkdir(parents=True, exist_ok=True)
        _copy_tree(src, target)
    for f in INCLUDE_FILES:
        src = REPO / f
        if src.is_file():
            shutil.copy2(src, base / f)
    for drop in DROP_FROM_DEPLOY:
        victim = base / "deploy" / drop
        if victim.is_dir():
            shutil.rmtree(victim)
        elif victim.is_file():
            victim.unlink()
    shutil.copy2(REPO / "deploy" / "portable" / "launch.py", base / "launch.py")
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    (base / "README-PORTABLE.txt").write_text(
        README.replace("{version}", version), encoding="utf-8")
    if runtime is not None:
        target = base / "runtime"
        if target.exists():
            shutil.rmtree(target)
        _copy_tree(runtime, target)
    (base / "state").mkdir(exist_ok=True)
    _write_launchers(base)
    return base


def zip_dir(folder: Path) -> Path:
    archive = folder.parent / f"{folder.name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(folder):
            for f in files:
                full = Path(root) / f
                z.write(full, full.relative_to(folder.parent))
    return archive


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="build.py",
                                 description="Assemble the portable AiDog folder")
    ap.add_argument("--runtime", default="",
                    help="prepared interpreter directory to bundle "
                         "(python.org embeddable / python-build-standalone)")
    ap.add_argument("--name", default="",
                    help="folder name (default: aidog-portable-<os>-<arch>)")
    ap.add_argument("--no-zip", action="store_true", help="leave the folder only")
    ap.add_argument("--out", default="",
                    help="output root (default: <repo>/dist/portable)")
    ap.add_argument("--check", action="store_true",
                    help="run the launcher's --check against the built folder")
    ap.add_argument("--voice", action="store_true",
                    help="install the pinned voice runtime packages into "
                         "the copied runtime (requires --runtime and network)")
    args = ap.parse_args(argv)

    osname = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    name = args.name or f"aidog-portable-{osname}-{arch}"
    runtime = Path(args.runtime).resolve() if args.runtime else None
    if runtime is not None and not runtime.is_dir():
        print(f"--runtime {runtime} is not a directory", file=sys.stderr)
        return 2
    out_dir = (Path(args.out).resolve() if args.out else OUT_ROOT) / osname
    out_dir.mkdir(parents=True, exist_ok=True)
    base = build(runtime, name, out_dir)
    if args.voice:
        if runtime is None:
            print("--voice requires --runtime for this machine", file=sys.stderr)
            return 2
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import voice_runtime  # noqa: PLC0415 — sibling build helper
        voice_runtime.install(base / "runtime",
                              voice_runtime.target_for_name(name))
    print(f"built {base} ({'bundled runtime' if runtime else 'system python'})")
    if args.check:
        launcher = base / ("runtime/python.exe" if (base / "runtime" /
                                                    "python.exe").is_file()
                           else "runtime/bin/python3")
        py = str(launcher) if launcher.is_file() else sys.executable
        rc = subprocess.call([py, "launch.py", "--check", "--no-browser"],
                             cwd=str(base))
        if rc != 0:
            print("check FAILED", file=sys.stderr)
            return rc
    if not args.no_zip:
        archive = zip_dir(base)
        size = archive.stat().st_size / 1e6
        print(f"zipped {archive} ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
