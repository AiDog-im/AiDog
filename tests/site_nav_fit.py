#!/usr/bin/env python3
"""The header has to fit the screen a person actually has (car SITE-8).

Measured defect, 2026-12-16: at **1366x768** -- an ordinary laptop -- the
header's right-hand controls hung **37.4px past the right edge**, so the
language toggle and the GitHub button were clipped and the twelve links ran
into the wordmark. The old breakpoint (1200) came from a measurement of the
wrong edge, so 1201..1360 shipped a header whose last two controls were
off-screen. Nobody sees that on the machine used for development (1920).

The rules this gate holds:
  * nothing in the header may paint outside the viewport, and the page may
    never scroll sideways;
  * the visible row is only allowed when the wordmark and the first link keep
    a real ink gap (>= 16px) -- below that, twelve uppercase links read as one
    run-on line and the burger takes over;
  * the burger is shown exactly when the row is not;
  * an OPEN menu covers the page: the header stops being glass while it is
    open (it used to blur the hero and let it read through the links);
  * every link stays inside the viewport once the menu is open.

    python3 tests/site_nav_fit.py     (rc 0 = pass)
"""
from __future__ import annotations

import functools
import http.server
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "site"
WIDTHS = (390, 768, 1024, 1280, 1366, 1440, 1600, 1920)

PROBE = """() => {
  const el = (s) => document.querySelector(s);
  const box = (s) => el(s) ? el(s).getBoundingClientRect() : null;
  const shown = (s) => { const e = el(s); return !!e && getComputedStyle(e).display !== 'none'; };
  const linksVisible = shown('.nav-links') && box('.nav-links').height > 4;
  return {
    vw: innerWidth,
    over: box('.nav-right') ? +(box('.nav-right').right - innerWidth).toFixed(1) : null,
    hscroll: document.documentElement.scrollWidth - innerWidth,
    burger: shown('.burger'),
    linksVisible,
    inkGap: linksVisible ? +(box('.nav-links').left - box('.brand').right).toFixed(1) : null,
    /* the CONTAINER box lies here: a flex row whose children cannot shrink
       still reports the container's width, so measure the last link itself */
    rowOverlap: linksVisible
      ? +(Math.max(...[...document.querySelectorAll('.nav-link')]
          .map((a) => a.getBoundingClientRect().right)) - box('.nav-right').left).toFixed(1)
      : null,
    linkTallest: document.querySelectorAll('.nav-link').length
      ? Math.max(...[...document.querySelectorAll('.nav-link')].map((a) => +a.getBoundingClientRect().height.toFixed(1)))
      : 0,
    targets: document.querySelectorAll('.nav-link').length,
    navBg: getComputedStyle(el('.nav')).backgroundColor,
    navBlur: getComputedStyle(el('.nav')).backdropFilter || getComputedStyle(el('.nav')).webkitBackdropFilter || 'none',
  };
}"""


def alpha(rgba: str) -> float:
    """The alpha channel of a computed `rgb()`/`rgba()` colour."""
    if "rgba" not in rgba:
        return 1.0
    parts = rgba[rgba.index("(") + 1:rgba.index(")")].split(",")
    return float(parts[3]) if len(parts) == 4 else 1.0


class Quiet(http.server.SimpleHTTPRequestHandler):
    """Serve the site without a line per request -- this runs after every edit."""

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib name
        return


def main() -> int:
    fails: list[str] = []
    handler = functools.partial(Quiet, directory=str(SITE))
    srv = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for w in WIDTHS:
                page = browser.new_page(viewport={"width": w, "height": 900})
                page.goto(f"http://127.0.0.1:{port}/index.html", wait_until="load")
                page.wait_for_timeout(250)
                m = page.evaluate(PROBE)
                where = f"{w}px"
                if m["over"] is not None and m["over"] > 0:
                    fails.append(f"{where}: the right-hand controls paint {m['over']}px past the edge")
                if m["hscroll"] > 0:
                    fails.append(f"{where}: the page scrolls sideways by {m['hscroll']}px")
                if m["targets"] < 12:
                    fails.append(f"{where}: only {m['targets']} nav targets are on the page")
                if m["linksVisible"]:
                    if m["burger"]:
                        fails.append(f"{where}: the burger and the full link row are shown together")
                    if m["inkGap"] is not None and m["inkGap"] < 16:
                        fails.append(f"{where}: only {m['inkGap']}px between the wordmark and the first link")
                    if m["rowOverlap"] is not None and m["rowOverlap"] > 1:
                        fails.append(f"{where}: the link row runs {m['rowOverlap']}px into the language "
                                     "toggle / GitHub button")
                    if m["linkTallest"] > 40:
                        fails.append(f"{where}: a nav link is {m['linkTallest']}px tall -- the row wrapped "
                                     "instead of handing over to the burger")
                elif not m["burger"]:
                    fails.append(f"{where}: the links are hidden and there is no burger -- the nav is unreachable")
                if m["burger"]:
                    page.click("#burger")
                    page.wait_for_timeout(450)
                    o = page.evaluate(PROBE)
                    if alpha(o["navBg"]) < 0.98 or o["navBlur"] != "none":
                        fails.append(f"{where}: the open menu is still glass ({o['navBg']}, blur {o['navBlur']}) -- "
                                     "the page reads through the links")
                    inside = page.evaluate("""() => {
                      const w = innerWidth;
                      return [...document.querySelectorAll('.nav-link')]
                        .filter((a) => { const r = a.getBoundingClientRect(); return r.right > w || r.left < 0; })
                        .map((a) => a.textContent.trim());
                    }""")
                    if inside:
                        fails.append(f"{where}: open menu pushes {len(inside)} link(s) out: {inside[:3]}")
                page.close()
            browser.close()
    finally:
        srv.shutdown()

    for f in fails:
        print("FAIL", f)
    print(f"{len(WIDTHS) - len(fails) if not fails else 0}/{len(WIDTHS)} widths clean"
          if not fails else f"{len(fails)} problem(s)")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
