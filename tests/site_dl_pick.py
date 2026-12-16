#!/usr/bin/env python3
"""Which file is mine? (car SITE-12, 0.5.181).

The download page lists seven archives in two tables. Someone who has never
installed this product reads the word "portable" and has to guess. Nothing on
the page said *this one is yours* -- the person who knows is the browser, and it
was the only party not asked.

This gate is written to fire on the failure modes that make such a hint worse
than no hint at all:

  * **a guess dressed as knowledge** -- the chip is not detectable, so a macOS
    visitor must get BOTH rows marked and a sentence saying where to look, never
    one row picked by a coin flip;
  * **a tablet told to install a desktop build** -- iPadOS reports `MacIntel`,
    so an iPad must be treated as unknown, not as a Mac;
  * **content that disappears without scripts** -- with JS disabled the page is
    unchanged: same seven rows, no badges, no line, and no row hidden. The
    picker is an addition, so losing it must lose nothing;
  * **a machine we cannot name** -- an unknown browser says so in words and
    still shows every row (a blank line or an empty table would be a lie about
    a real machine);
  * **the marked row pointing at the wrong archive** -- a marked row's file name
    must belong to that platform, so the badge cannot end up beside a file the
    marked machine cannot run;
  * **the sentence stranded in English** -- switching to Chinese must translate the
    line, the mark, and the how-to in the same breath as the rest of the page;
  * **"yours" carried by a shape** (car SITE-19) -- the mark is an arrow in front
    of the FILENAME, and a screen reader must hear the words (`this computer:`
    before the file) rather than lose the only thing that says the row is the
    reader's. A glyph and a tinted row are both silent to a screen reader, so
    the gate reads the accessible text, not the glyph.

    python3 tests/site_dl_pick.py       (rc 0 = pass)
"""
from __future__ import annotations

import functools
import html
import http.server
import json
import re
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "site"
ROWS = 7                     # three window files + four folders

# One probe answers for both languages and both sides of the picker.
PROBE = """() => {
  const line = document.getElementById('dlPick');
  const rows = [...document.querySelectorAll('.dl-table tbody tr')];
  return {
    rows: rows.length,
    line: line ? line.textContent.trim() : '',
    tagged: rows.filter((r) => r.getAttribute('data-own') === '1').length,
    marked: rows.map((r) => ({
      own: r.getAttribute('data-own') === '1',
      file: ((r.querySelector('code') || {}).textContent || '').trim(),
      machine: ((r.querySelector('td[data-i18n]') || {}).textContent || '').trim(),
      arrow: ((r.querySelector('td .dl-mark .dl-arrow') || {}).textContent || '').trim(),
      arrowHidden: (() => {
        const a = r.querySelector('td .dl-mark .dl-arrow');
        return a ? a.getAttribute('aria-hidden') : null;
      })(),
      spoken: ((r.querySelector('td .dl-mark .sr-only') || {}).textContent || '').trim(),
      // the mark must sit in front of the filename, not beside the machine
      beforeFile: (() => {
        const m = r.querySelector('.dl-mark');
        const code = r.querySelector('td code');
        if (!m || !code) return null;
        return !!(m.compareDocumentPosition(code) & Node.DOCUMENT_POSITION_FOLLOWING);
      })(),
      oldBadge: r.querySelectorAll('.dl-mine').length,
      background: getComputedStyle(r.querySelector('td') || r).backgroundColor,
    })),
    hidden: rows.filter((r) => getComputedStyle(r).display === 'none').length,
    lang: document.documentElement.lang,
  };
}"""

# A machine and the archive suffixes that can run on it. The badge must never
# sit beside a file from another column of this table.
CAN_RUN = {
    "win": (".exe", "-windows.zip"),
    "mac": ("mac-arm64.zip", "mac-x64.zip", "macos.zip", "macos-x64.zip"),
    "linux": ("-linux.zip",),
}


class Server(socketserver.TCPServer):
    """A torn-down browser context aborts in-flight requests; that is not a
    gate failure and must not print a traceback per aborted request."""

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib name
        return


# The three steps above the tables describe a road, not both roads. A person who
# chose the window app was told to unzip a folder; a person on Linux read a
# paragraph that only knew about macOS and Windows. The check below is on the
# packs, because that is where the words live and it needs no browser.
STEP_TOKENS = {
    "en": {"window": "double-click", "folder": "Start AiDog",
           "app": "app", "archive": "archive"},
    "zh": {"window": "\u53cc\u51fb", "folder": "Start AiDog",
           "app": "App", "archive": "\u538b\u7f29\u5305"},
}


def check_steps(fails: list[str]) -> None:
    for lang, tok in STEP_TOKENS.items():
        pack = json.loads((SITE / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        step3 = pack.get("dl.step3Body", "")
        step2 = pack.get("dl.step2Body", "")
        title = pack.get("dl.step3Title", "")
        if tok["window"] not in step3:
            fails.append(f"steps[{lang}]: step 3 never names the window road "
                         f"(no {tok['window']!r})")
        if tok["folder"] not in step3:
            fails.append(f"steps[{lang}]: step 3 never names the folder road "
                         f"(no {tok['folder']!r})")
        if tok["app"] not in step2 or tok["archive"] not in step2:
            fails.append(f"steps[{lang}]: step 2 describes one kind of file, "
                         "not both")
        # a no-JS visitor reads the inline fallback in download.html, not the
        # pack; leaving the old sentences there keeps the wrong instruction for
        # exactly the person who cannot ask a script for help
        page = (SITE / "download.html").read_text(encoding="utf-8")
        for key in ("dl.step1Body", "dl.step2Body", "dl.step3Title", "dl.step3Body"):
            m = re.search(r'data-i18n="' + re.escape(key) + r'">(.*?)</', page, re.S)
            if not m:
                fails.append(f"steps[{lang}]: download.html has no inline {key}")
            elif lang == "en" and html.unescape(m.group(1)) != pack[key]:
                fails.append(f"steps[en]: the inline {key} is not the pack's "
                             "sentence -- a reader without scripts gets the old one")
        if "nzip" in title or "\u89e3\u538b" in title:
            fails.append(f"steps[{lang}]: step 3's heading still orders an unzip "
                         f"({title!r}) -- that is only true of one of the two roads")


def main() -> int:
    fails: list[str] = []
    check_steps(fails)
    handler = functools.partial(Quiet, directory=str(SITE))
    srv = Server(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/download.html"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1 -- without scripts the page is exactly the table it always was
            nojs = browser.new_context(java_script_enabled=False,
                                       viewport={"width": 1440, "height": 900})
            page = nojs.new_page()
            page.goto(url, wait_until="load")
            m = page.evaluate(PROBE)
            if m["rows"] != ROWS:
                fails.append(f"no-JS: {m['rows']} file rows, expected {ROWS}")
            if m["tagged"] or m["line"]:
                fails.append("no-JS: the picker ran without scripts "
                             f"(tagged={m['tagged']} line={m['line'][:40]!r})")
            if m["hidden"]:
                fails.append(f"no-JS: {m['hidden']} row(s) hidden")
            page.close()
            nojs.close()

            def visit(user_agent: str, touch: int = 0, width: int = 1440) -> dict:
                ctx = browser.new_context(viewport={"width": width, "height": 900},
                                          user_agent=user_agent)
                if touch:
                    ctx.add_init_script(
                        f"Object.defineProperty(navigator, 'maxTouchPoints', "
                        f"{{get: () => {touch}}});")
                page = ctx.new_page()
                page.goto(url, wait_until="load")
                page.wait_for_timeout(500)
                snap = page.evaluate(PROBE)
                page.close()
                ctx.close()
                return snap

            WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
            MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
            LINUX = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
            IPAD = ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
                    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

            # 2 -- a Windows machine gets both Windows rows and only those
            w = visit(WIN)
            if w["tagged"] != 2:
                fails.append(f"Windows: {w['tagged']} row(s) marked, expected 2")
            for row in w["marked"]:
                if row["own"] and not row["file"].endswith(CAN_RUN["win"]):
                    fails.append(f"Windows: {row['file']!r} is marked but is not a "
                                 "Windows file")
                if row["own"] and "Windows" not in row["machine"]:
                    fails.append(f"Windows: a marked row reads {row['machine']!r}")
            if "Windows" not in w["line"]:
                fails.append(f"Windows: the line does not name the machine ({w['line'][:60]!r})")
            if w["hidden"]:
                fails.append(f"Windows: {w['hidden']} row(s) hidden -- the table must stay whole")

            # 3 -- a Mac gets BOTH chip rows and a sentence about the chip,
            #      because no browser can tell Apple Silicon from Intel
            mac = visit(MAC)
            # two window builds (arm64 + x64) and two folders: macOS is the one
            # machine this page splits by chip, which is exactly why the chip
            # sentence has to be there instead of a guess.
            if mac["tagged"] != 4:
                fails.append(f"macOS: {mac['tagged']} row(s) marked, expected 4 "
                             "(two window builds + two folders)")
            if "Chip" not in mac["line"] and "chip" not in mac["line"]:
                fails.append(f"macOS: the line does not explain the chip choice ({mac['line'][:80]!r})")
            for row in mac["marked"]:
                if row["own"] and not row["file"].endswith(CAN_RUN["mac"]):
                    fails.append(f"macOS: {row['file']!r} is marked but is not a macOS file")

            # 4 -- a Linux machine marks the one Linux folder
            lx = visit(LINUX)
            if lx["tagged"] != 1:
                fails.append(f"Linux: {lx['tagged']} row(s) marked, expected 1")
            for row in lx["marked"]:
                if row["own"] and not row["file"].endswith(CAN_RUN["linux"]):
                    fails.append(f"Linux: {row['file']!r} is marked but is not a Linux file")

            # 5 -- an iPad reports MacIntel and must NOT be treated as a Mac
            ipad = visit(IPAD, touch=5, width=820)
            if ipad["tagged"]:
                fails.append(f"iPad: {ipad['tagged']} row(s) marked -- a tablet was "
                             "offered a desktop build")
            if not ipad["line"]:
                fails.append("iPad: no line at all -- an unknown machine must still be told something")

            # 6 -- the mark is an arrow before the FILE, and the words are
            #      still there for a screen reader (a glyph alone says nothing)
            w2 = visit(WIN)
            own = [r for r in w2["marked"] if r["own"]]
            if not any(r["arrow"] for r in own):
                fails.append("the marked row carries no arrow")
            if any(r["arrowHidden"] != "true" for r in own):
                fails.append("the arrow is not aria-hidden -- a screen reader "
                             "would read a glyph")
            if not all(r["spoken"] for r in own):
                fails.append("the marked row says nothing to a screen reader")
            if not all(r["beforeFile"] for r in own):
                fails.append("the mark is not in front of the filename")
            if any(r["oldBadge"] for r in w2["marked"]):
                fails.append("the old .dl-mine badge is still on the page")
            if not any(r["background"] not in ("rgba(0, 0, 0, 0)", "transparent")
                       for r in w2["marked"] if r["own"]):
                fails.append("the marked row is not visually marked (background unchanged)")

            # 7 -- Chinese: the line, the badge and the chip note all translate
            ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                      user_agent=MAC, locale="zh-CN")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url, wait_until="load")
            page.evaluate("() => document.getElementById('langBtn').click()")
            page.wait_for_timeout(700)
            zh = page.evaluate(PROBE)
            if zh["lang"] != "zh-Hans":
                fails.append(f"zh: the page language is {zh['lang']!r}")
            MINE_ZH, CHIP_ZH = "\u8fd9\u53f0\u7535\u8111", "\u82af\u7247"  # pack words
            if MINE_ZH not in zh["line"] and "macOS" not in zh["line"]:
                fails.append(f"zh: the line stayed English ({zh['line'][:60]!r})")
            spoken = [r["spoken"] for r in zh["marked"] if r["own"]]
            if not spoken or any(MINE_ZH not in b for b in spoken):
                fails.append(f"zh: what a screen reader hears stayed English "
                             f"({spoken[:2]!r})")
            if CHIP_ZH not in zh["line"]:
                fails.append(f"zh: the chip note stayed English ({zh['line'][:60]!r})")
            if errors:
                fails.append(f"zh: page errors {errors[:2]}")
            page.close()
            ctx.close()
            browser.close()
    finally:
        srv.shutdown()

    for f in fails:
        print("FAIL", f)
    print("PASS Windows 2 · macOS 4 + chip note · Linux 1 · iPad 0 · no-JS unchanged · zh translated"
          if not fails else f"{len(fails)} problem(s)")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
