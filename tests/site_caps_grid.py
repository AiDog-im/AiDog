#!/usr/bin/env python3
"""Eighteen capability cards, all of them on the page (car SITE-18).

Car SITE-10 folded the capabilities grid to six cards behind one button, on the
argument that eighteen cards is a page of its own. It was half right: the grid
*is* the page a reader came for -- this is the only place the eighteen things
the dog can do are named -- and the button added a click between the reader and
the list they were already scrolling through. The note under the button ("six
cards is what fits on a screen; the rest are one click away") admitted the
shape problem instead of fixing it.

So the fold is gone: markup, script, CSS rule and three keys. This gate holds
the page that remains:

  * eighteen cards, and every one of them visible -- with scripts and without,
    at phone and desktop width, because a fold that survives in either
    direction is the same bug half-fixed;
  * no fold button and no dead markup left behind (#capsMore, .caps-more,
    .caps-more-note all absent) -- a gate that only counted cards would pass on
    a page that still shipped an empty button;
  * no key named caps.more / caps.less / caps.moreNote in either pack, so the
    copy that promised a fold cannot come back without this gate noticing;
  * the group bands exist, each carries a non-empty label, and each is
    followed by a <section> -- a band with nothing under it is a heading that
    lies about what comes next;
  * no page errors on load.

    python3 tests/site_caps_grid.py     (rc 0 = pass)
"""
from __future__ import annotations

import functools
import http.server
import json
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "site"
CARDS = 18
BANDS = 3  # car SITE-17: the watch band went; the page spoke the same heading twice
DEAD_KEYS = ("caps.more", "caps.less", "caps.moreNote")

PROBE = """() => {
  const grid = document.getElementById('capsGrid');
  const cards = grid ? [...grid.children].filter((c) => c.classList.contains('feature')) : [];
  return {
    cards: cards.length,
    shown: cards.filter((c) => {
      const s = getComputedStyle(c);
      return s.display !== 'none' && s.visibility !== 'hidden' && c.offsetHeight > 0;
    }).length,
    fold: {
      button: !!document.getElementById('capsMore'),
      block: document.querySelectorAll('.caps-more, .caps-more-note').length,
      folded: grid ? grid.classList.contains('is-folded') : null,
    },
    bands: [...document.querySelectorAll('.group-band')].map((b) => ({
      key: (b.querySelector('.gb-k') || {}).textContent?.trim() || '',
      next: (b.nextElementSibling || {}).tagName || '',
    })),
  };
}"""


class Server(socketserver.TCPServer):
    """A closed browser tab is not an error -- Chromium aborts in-flight
    requests when a context is torn down, and the default handler would print a
    traceback for each one."""

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class Quiet(http.server.SimpleHTTPRequestHandler):
    """Serve the site without a line per request -- this runs after every edit."""

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib name
        return


def main() -> int:
    fails: list[str] = []
    for name in ("en", "zh"):
        pack = json.loads((SITE / "i18n" / f"{name}.json").read_text(encoding="utf-8"))
        for key in DEAD_KEYS:
            if key in pack:
                fails.append(f"{name}.json still carries {key!r} -- the fold's copy outlived the fold")

    handler = functools.partial(Quiet, directory=str(SITE))
    srv = Server(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/index.html"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1 -- a reader without scripts keeps every card (unchanged promise)
            nojs = browser.new_context(java_script_enabled=False, viewport={"width": 1440, "height": 900})
            page = nojs.new_page()
            page.goto(url, wait_until="load")
            m = page.evaluate(PROBE)
            if m["cards"] != CARDS:
                fails.append(f"no-JS: {m['cards']} cards in the grid, expected {CARDS}")
            if m["shown"] != CARDS:
                fails.append(f"no-JS: only {m['shown']} of {CARDS} cards visible")
            page.close()
            nojs.close()

            # 2 -- with scripts, at both ends of the width range, nothing hides
            for width in (1440, 390):
                page = browser.new_page(viewport={"width": width, "height": 900})
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(url, wait_until="load")
                page.wait_for_timeout(400)
                m = page.evaluate(PROBE)
                if m["cards"] != CARDS:
                    fails.append(f"{width}px: {m['cards']} cards in the grid, expected {CARDS}")
                if m["shown"] != CARDS:
                    fails.append(f"{width}px: {m['shown']} of {CARDS} cards visible -- the fold came back")
                f = m["fold"]
                if f["button"]:
                    fails.append(f"{width}px: #capsMore still on the page")
                if f["block"]:
                    fails.append(f"{width}px: {f['block']} fold elements (.caps-more/.caps-more-note) still in markup")
                if f["folded"]:
                    fails.append(f"{width}px: the grid still carries .is-folded")
                if width == 1440:
                    if len(m["bands"]) != BANDS:
                        fails.append(f"{len(m['bands'])} group bands on the page, expected {BANDS}")
                    for b in m["bands"]:
                        if not b["key"]:
                            fails.append("a group band has an empty label")
                        if b["next"] != "SECTION":
                            fails.append(f"group band {b['key']!r} is followed by <{b['next'].lower()}> instead of a section")
                if errors:
                    fails.append(f"{width}px page errors: {errors[:3]}")
                page.close()
            browser.close()
    finally:
        srv.shutdown()

    for f in fails:
        print("FAIL", f)
    print("PASS eighteen cards, both widths, scripts or none -- three bands above three sections"
          if not fails else f"{len(fails)} problem(s)")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
