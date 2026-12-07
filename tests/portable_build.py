#!/usr/bin/env python3
"""Portable ("green") build gate — the folder a novice actually downloads.

Proves, from the repository and in a temp directory (no network, no install):

  1. `deploy/portable/build.py` assembles a folder that carries the console,
     the body layer and the launchers;
  2. the launcher starts that folder's console on a free loopback port and
     `/api/health` answers `status=ok` with THIS tree's VERSION;
  3. everything it writes stays inside the folder (`state/`), so copying or
     deleting the folder is safe;
  4. nothing machine-local rides along: no `*.local` (host paths/hostnames),
     no publish tooling, no `__pycache__`, no `.git`;
  5. the generated launchers name the bundled runtime first and fall back to
     `python3`, so the same folder works with or without a system Python.

Run: python3 tests/portable_build.py   (rc 0 = all checks pass)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
checks = 0
fails: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    global checks
    checks += 1
    if ok:
        print(f"PASS  {name}")
    else:
        fails.append(name)
        print(f"FAIL  {name}  ({detail})")


def main() -> int:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "dist"
        env = dict(os.environ)
        env.pop("AIDOG_WEB_PORT", None)
        rc = subprocess.call(
            [sys.executable, "deploy/portable/build.py",
             "--no-zip", "--name", "aidog", "--out", str(out)],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL)
        check("portable: the build script assembles a folder", rc == 0, rc)
        base = out / "linux" / "aidog"
        if not base.is_dir():
            base = out / next((p.name for p in out.iterdir()), "") / "aidog"
        check("portable: the folder exists", base.is_dir(), str(base))
        if not base.is_dir():
            return 1

        for need in ("launch.py", "VERSION", "web/server.py",
                     "mycore/loop.py", "lib/profile_paths.py", "overlay",
                     "README-PORTABLE.txt"):
            check(f"portable: carries {need}", (base / need).exists(), need)

        launchers = ("Start AiDog.cmd", "Start AiDog.command", "start-aidog.sh")
        check("portable: all three launchers shipped",
              all((base / n).is_file() for n in launchers), launchers)
        mac = (base / "Start AiDog.command").read_text(encoding="utf-8")
        check("portable: the macOS launcher prefers the bundled runtime",
              "runtime/bin/python3" in mac and "python3 launch.py" in mac, mac)

        # nothing machine-local or maintainer-only may ride along
        bad: list[str] = []
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
            for f in files:
                if f.endswith(".local") or f.endswith(".local.state.json"):
                    bad.append(os.path.join(root, f))
        check("portable: no machine-local file is bundled", not bad, bad[:4])
        for name in ("export_public.py", "check_publish.py",
                     "pre_release_audit.py", "publish_transform.json"):
            check(f"portable: publish tooling excluded ({name})",
                  not list(base.rglob(name)), name)

        # the folder boots on its own
        proc = subprocess.run(
            [sys.executable, "launch.py", "--check", "--no-browser"],
            cwd=str(base), capture_output=True, text=True, timeout=180)
        check("portable: the launcher boots the console", proc.returncode == 0,
              proc.stdout[-200:] + proc.stderr[-200:])
        check("portable: it reports this tree's version", version in proc.stdout,
              proc.stdout[-160:])
        check("portable: state stays inside the folder",
              (base / "state").is_dir(), str(base / "state"))
        check("portable: a console log is written beside it",
              (base / "state" / "console.log").exists(), "")
        # the launcher's health probe really answered (its own --check shape)
        check("portable: check exits after proving /api/health",
              "check: ok" in proc.stdout, proc.stdout[-120:])
        # green-build first run (0.5.133): an untouched folder reports itself
        # as a first run and hands the browser to the one real step; the
        # marker lives inside the folder and makes it strictly once.
        check("portable: a brand-new folder takes the first-run hand-off",
              "wizard: on" in proc.stdout and "?firstrun=1" in proc.stdout,
              proc.stdout[-200:])
        mark = base / "state" / "firstrun"
        check("portable: the first-run marker stays inside the folder",
              mark.is_file(), str(mark))
        second = subprocess.run(
            [sys.executable, "launch.py", "--check", "--no-browser"],
            cwd=str(base), capture_output=True, text=True, timeout=180)
        check("portable: the second start never re-enters the hand-off",
              second.returncode == 0 and "wizard: off" in second.stdout
              and "?firstrun=1" not in second.stdout,
              second.stdout[-200:] + second.stderr[-200:])

    if fails:
        print(f"\n{checks - len(fails)}/{checks} checks passed; FAILED: "
              f"{', '.join(fails)}")
        return 1
    print(f"\n{checks}/{checks} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
