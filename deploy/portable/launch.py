#!/usr/bin/env python3
"""I'm AiDog — portable launcher (green build: unzip, double-click, done).

Owner decree 2026-12-07: the product must be usable as a portable folder on
Windows and macOS, with no installer, no administrator rights and no paid
signing — like AIBOX, but with the product itself inside the folder.

What it does, in order:
  1. resolves a Python (the bundled `runtime/` first, then the system one);
  2. keeps EVERYTHING inside this folder (state, sessions, profiles, logs)
     by exporting the state seams the product already honours;
  3. starts the console (web/server.py) on a free loopback port;
  4. waits for /api/health, prints the URL and opens the browser;
  5. stays in the foreground as the parent: closing it stops the console.

Deliberately NOT done here: no tmux, no service/daemon, no Telegram bot, no
network beyond loopback, no writes outside the folder. The console is the
whole product for a desktop user; the bot legs are an operator concern and
have their own boot path (`deploy/boot_services.sh`).

`--check` is the CI shape: start, prove /api/health answers with the version
this folder carries, then exit 0 (no browser, no waiting for a human).
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE = BASE / "state"
LOG = STATE / "console.log"
HEALTH_TIMEOUT_S = 90.0


def _runtime_python() -> str:
    """The interpreter to run the console with.

    A bundled runtime wins: `runtime/python.exe` (Windows embeddable layout)
    or `runtime/bin/python3` (standalone builds). Otherwise the launcher falls
    back to the interpreter running THIS script, then to whatever `python3`
    the PATH offers — the launcher itself is stdlib-only, so any 3.9+ works.
    """
    win = BASE / "runtime" / "python.exe"
    if win.is_file():
        return str(win)
    posix = BASE / "runtime" / "bin" / "python3"
    if posix.is_file():
        return str(posix)
    for name in ("python3", "python"):
        import shutil
        found = shutil.which(name)
        if found:
            return found
    return sys.executable


def _free_port() -> int:
    """A loopback port nobody else holds right now (the console re-checks the
    bind itself; this only avoids the 19167 collision with a dev install)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _env(port: int) -> dict:
    env = dict(os.environ)
    env["AIDOG_WEB_PORT"] = str(port)
    # green contract: nothing leaves this folder
    env["AIDOG_MC_STATE"] = str(STATE)
    env["AIDOG_PROFILES_DIR"] = str(BASE / "profiles")
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONHOME", None)      # an embeddable runtime must not inherit one
    env.pop("AIDOG_PROFILE", None)   # a portable folder is its own profile
    return env


def _wait_health(port: int, expect_version: str | None) -> dict:
    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.monotonic() + HEALTH_TIMEOUT_S
    last = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                doc = json.loads(r.read().decode("utf-8"))
            if isinstance(doc, dict) and doc.get("status") == "ok":
                if expect_version and doc.get("version") != expect_version:
                    last = f"version {doc.get('version')} != {expect_version}"
                else:
                    return doc
        except (urllib.error.URLError, OSError, ValueError) as e:  # not up yet
            last = type(e).__name__
        time.sleep(0.4)
    raise SystemExit(f"console did not answer on {url} within "
                     f"{int(HEALTH_TIMEOUT_S)}s ({last or 'no error'}); "
                     f"see {LOG}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="launch.py", add_help=True,
                                 description="Start the portable AiDog console")
    ap.add_argument("--check", action="store_true",
                    help="start, prove /api/health, exit (CI shape)")
    ap.add_argument("--no-browser", action="store_true",
                    help="never open the browser")
    ap.add_argument("--port", type=int, default=0,
                    help="force a loopback port (default: any free port)")
    args = ap.parse_args(argv)

    version = (BASE / "VERSION").read_text(encoding="utf-8").strip() \
        if (BASE / "VERSION").is_file() else "0.0.0"
    STATE.mkdir(parents=True, exist_ok=True)
    port = args.port or _free_port()
    py = _runtime_python()
    server = BASE / "web" / "server.py"
    if not server.is_file():
        raise SystemExit(f"missing {server} — this folder is not a complete "
                         "portable build")

    print(f"I'm AiDog {version} — starting the console on "
          f"http://127.0.0.1:{port}/")
    log_fh = LOG.open("ab")
    child = subprocess.Popen([py, "server.py"], cwd=str(BASE / "web"),
                             env=_env(port), stdout=log_fh,
                             stderr=subprocess.STDOUT)
    try:
        _wait_health(port, version if args.check else None)
    except BaseException:
        child.terminate()
        raise
    url = f"http://127.0.0.1:{port}/"
    print(f"ready: {url}")
    if args.check:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
        print("check: ok")
        return 0
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:                    # noqa: BLE001 — headless is fine
            pass
    print("close this window (or press Ctrl+C) to stop the console")
    try:
        return child.wait()
    except KeyboardInterrupt:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
        return 0


if __name__ == "__main__":
    sys.exit(main())
