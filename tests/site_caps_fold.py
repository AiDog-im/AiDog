#!/usr/bin/env python3
"""Six capability cards, then one button (car SITE-10).

The capabilities grid is eighteen cards. Eighteen cards is not a paragraph of
the page, it is a page of its own -- a reader scrolling for the skills section
walks through four screens of features they did not ask for yet. So the grid
ships folded to six with one button that names the number behind it.

The fold is a **script's** decision, not the markup's, and this gate holds both
halves of that sentence:

  * with JS disabled every one of the eighteen cards is visible -- a reader who
    blocks scripts loses the six-card shape, never the content;
  * with JS the six-card fold is real (`display: none` on the rest, not a
    visual trick), the button says how many are behind it, and `aria-expanded`
    tracks the truth so a screen reader hears the same thing a sighted reader
    sees;
  * clicking opens all eighteen, clicking again closes them;
  * the four group bands exist, each carries a non-empty label, and each is
    followed by a section -- a band with nothing under it is a heading that
    lies about what comes next.

    python3 tests/site_caps_fold.py     (rc 0 = pass)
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
CARDS = 18
FOLDED = 6

PROBE = """() => {
  const grid = document.getElementById('capsGrid');
  const btn = document.getElementById('capsMore');
  const cards = grid ? [...grid.children].filter((c) => c.classList.contains('feature')) : [];
  return {
    cards: cards.length,
    shown: cards.filter((c) => getComputedStyle(c).display !== 'none').length,
    label: btn ? btn.textContent.trim() : null,
    expanded: btn ? btn.getAttribute('aria-expanded') : null,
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
    handler = functools.partial(Quiet, directory=str(SITE))
    srv = Server(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/index.html"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1 -- a reader without scripts keeps every card
            nojs = browser.new_context(java_script_enabled=False, viewport={"width": 1440, "height": 900})
            page = nojs.new_page()
            page.goto(url, wait_until="load")
            m = page.evaluate(PROBE)
            if m["cards"] != CARDS:
                fails.append(f"no-JS: {m['cards']} cards in the grid, expected {CARDS}")
            if m["shown"] != m["cards"]:
                fails.append(f"no-JS: only {m['shown']} of {m['cards']} cards visible -- the fold leaked into markup")
            page.close()
            nojs.close()

            # 2 -- with scripts: folded, honest label, and it opens and closes
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url, wait_until="load")
            page.wait_for_timeout(400)
            m = page.evaluate(PROBE)
            if m["cards"] != CARDS:
                fails.append(f"{m['cards']} cards in the grid, expected {CARDS}")
            if m["shown"] != FOLDED:
                fails.append(f"folded: {m['shown']} cards visible, expected {FOLDED}")
            if m["expanded"] != "false":
                fails.append(f"folded: aria-expanded is {m['expanded']!r}, expected 'false'")
            if not m["label"] or str(CARDS) not in m["label"]:
                fails.append(f"folded: the button does not name the number behind it ({m['label']!r})")
            if len(m["bands"]) != 4:
                fails.append(f"{len(m['bands'])} group bands on the page, expected 4")
            for b in m["bands"]:
                if not b["key"]:
                    fails.append("a group band has an empty label")
                if b["next"] != "SECTION":
                    fails.append(f"group band {b['key']!r} is followed by <{b['next'].lower()}> instead of a section")

            page.click("#capsMore")
            page.wait_for_timeout(400)
            o = page.evaluate(PROBE)
            if o["shown"] != CARDS:
                fails.append(f"opened: {o['shown']} cards visible, expected {CARDS}")
            if o["expanded"] != "true":
                fails.append(f"opened: aria-expanded is {o['expanded']!r}, expected 'true'")
            if str(CARDS) in (o["label"] or ""):
                fails.append(f"opened: the button still advertises {CARDS} ({o['label']!r})")

            page.click("#capsMore")
            page.wait_for_timeout(400)
            c = page.evaluate(PROBE)
            if c["shown"] != FOLDED:
                fails.append(f"closed again: {c['shown']} cards visible, expected {FOLDED}")
            if c["expanded"] != "false":
                fails.append(f"closed again: aria-expanded is {c['expanded']!r}, expected 'false'")

            if errors:
                fails.append(f"page errors: {errors[:3]}")
            page.close()
            browser.close()
    finally:
        srv.shutdown()

    for f in fails:
        print("FAIL", f)
    print("PASS folded six, opened eighteen, closed six -- four bands above four sections"
          if not fails else f"{len(fails)} problem(s)")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
