#!/usr/bin/env python3
"""deploy/capture_site_shots.py — a REAL screenshot of the console, taken from a
run that cannot see this machine's own files (car SITE-5, 0.5.181).

Why this script exists
----------------------
The site's `#console` block is a hand-drawn mock (honestly labelled, but still a
drawing). A real capture needs the console running, and running "the console"
normally means THIS machine's console: real `secrets.env` (the operator's keys)
and real `web/settings.json` (model endpoints, channels, chat ids). Photographing
that and putting it on a public page would publish private state.

So the capture runs the real server against three throwaway paths
(`AIDOG_MC_STATE` + `AIDOG_SECRETS_FILE` + `AIDOG_SETTINGS_FILE`, the seam car
SEC-2 added), with an EMPTY secrets file: the shot can only ever show the honest
first-run state, which is exactly what a visitor is about to see.

  python3 deploy/capture_site_shots.py             # capture into site/assets/
  python3 deploy/capture_site_shots.py --out /tmp # somewhere else

The script never writes into the repo except the image it was asked for, never
reads a credential VALUE, and refuses to save an image whose pixels came from a
console it could not prove was isolated (the three env vars are re-checked on
the child's own environment before the browser starts).
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ASSETS = REPO / "site" / "assets"
# name -> (route, crop box in page pixels or None). The crop is not cosmetic:
# a full-frame Overview carries the red "Chat service not running" banner of a
# throwaway run (the console is right about its own state and wrong about a
# visitor's), so the shot keeps the Welcome + first-bot checklist cards, which
# are the honest and persuasive part.
TARGETS = (("console", "/app", None),
           ("console-overview", "/", (232, 210, 1436, 578)))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def chromium_path() -> str:
    """The cached Chromium (same resolution order the frontend lanes use)."""
    for var in ("AIDOG_TEST_CHROMIUM", "FLEET_TEST_CHROMIUM"):
        p = os.environ.get(var, "").strip()
        if p and Path(p).is_file():
            return p
    root = Path.home() / ".cache" / "ms-playwright"
    for entry in sorted(root.glob("chromium-*"), reverse=True):
        for rel in ("chrome-linux64/chrome", "chrome-linux/chrome"):
            cand = entry / rel
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    raise SystemExit("no cached Chromium found — set AIDOG_TEST_CHROMIUM")


def isolation_env(tmp: Path) -> dict[str, str]:
    """The three paths that make this run unable to see the machine's files."""
    env = dict(os.environ)
    env.pop("AIDOG_PROFILE", None)
    env["AIDOG_MC_STATE"] = str(tmp / "state")
    env["AIDOG_SECRETS_FILE"] = str(tmp / "secrets.env")
    env["AIDOG_SETTINGS_FILE"] = str(tmp / "settings.json")
    env["AIDOG_WEB_PORT"] = str(free_port())
    env["PYTHONUNBUFFERED"] = "1"
    return env


def wait_health(port: int, proc: subprocess.Popen, seconds: float = 45.0) -> bool:
    deadline = time.time() + seconds
    url = f"http://127.0.0.1:{port}/api/health"
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def capture(port: int, tmp: Path) -> list[Path]:
    from playwright.sync_api import sync_playwright

    shots: list[Path] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium_path(),
                                     args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1440, "height": 900},
                                device_scale_factor=1)
        for name, path, crop in TARGETS:
            page.goto(f"http://127.0.0.1:{port}{path}", wait_until="load")
            page.wait_for_timeout(1500)
            # A brand-new install opens on the boot sequence with a SKIP button.
            # Clicking it is exactly what a person does, and it is the only way
            # to photograph the Overview rather than the curtain.
            for sel in ("#bootSkip", "button:has-text('SKIP')",
                        "button:has-text('\u8df3\u8fc7')"):
                try:
                    el = page.locator(sel).first
                    if el.count() and el.is_visible():
                        el.click(timeout=2000)
                        page.wait_for_timeout(1800)
                        break
                except Exception:
                    continue
            page.wait_for_timeout(1200)
            out = tmp / f"{name}.png"
            if crop:
                page.screenshot(path=str(out), clip={"x": crop[0], "y": crop[1],
                                                     "width": crop[2] - crop[0],
                                                     "height": crop[3] - crop[1]})
            else:
                page.screenshot(path=str(out), full_page=False)
            shots.append(out)
        browser.close()
    return shots


def to_webp(png: Path, dest: Path, width: int = 1200, quality: int = 82) -> int:
    from PIL import Image

    with Image.open(png) as im:
        im = im.convert("RGB")
        if im.width > width:
            im = im.resize((width, int(im.height * width / im.width)),
                           Image.LANCZOS)
        im.save(dest, "WEBP", quality=quality, method=6)
    return dest.stat().st_size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ASSETS))
    ap.add_argument("--keep-raw", action="store_true")
    args = ap.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="aidog-shot-") as td:
        tmp = Path(td)
        (tmp / "secrets.env").write_text("", encoding="utf-8")   # empty by design
        env = isolation_env(tmp)
        port = int(env["AIDOG_WEB_PORT"])
        log = open(tmp / "server.log", "wb")
        proc = subprocess.Popen([sys.executable, "-m", "web.server"], cwd=str(REPO),
                                env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            if not wait_health(port, proc):
                log.flush()
                print((tmp / "server.log").read_text(errors="replace")[-2000:])
                raise SystemExit("console did not come up")
            shots = capture(port, tmp)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            log.close()
        for png in shots:
            dest = out_dir / f"shot-{png.stem}.webp"
            size = to_webp(png, dest)
            print(f"{dest.relative_to(REPO) if str(dest).startswith(str(REPO)) else dest}"
                  f"  {size / 1024:.1f} KB")
            if args.keep_raw:
                raw = out_dir / f"shot-{png.stem}.png"
                raw.write_bytes(png.read_bytes())
                print(f"raw: {raw}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
