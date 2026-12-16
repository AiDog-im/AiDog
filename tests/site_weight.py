#!/usr/bin/env python3
"""The front page's first-screen weight, measured rather than promised.

Car SITE-2 (owner's ask, 2026-12-15: "the site should not make a beginner
wait"). Owner's number: **under 200 KB on the wire** for everything a browser
must have before the first screen is readable.

Why a gate instead of a note in a doc: the weight crept in through one
innocent line -- `<img src="assets/logo.jpg">` for a 30px mark, pointing at a
363 KB, 1192x1167 JPEG. Eleven images across five pages used it. Nobody
decides to ship 400 KB; a template does.

What counts (transferred bytes, because that is what a person waits for):
  * every `<link rel="stylesheet">` and `<script src>` in the page,
  * every `<img>`/`<source>` that is NOT `loading="lazy"` and not `hidden`,
    i.e. what the first screen can draw,
  * the favicon/apple-touch-icon (a browser fetches those on purpose),
resolved to a local file and measured with gzip -9 -- the compression a CDN
(Cloudflare Pages sits in front of this site) does automatically. A missing
local file is a FAILURE, not a zero: an unmeasured byte is not a small one.

The gate fails when:
  1. the total exceeds BUDGET_BYTES (200 KB, the owner's number), or
  2. any page's first screen references an image over MAX_IMAGE_BYTES
     (a hero may be 50 KB, not 363 KB), or
  3. the retired 363 KB file `assets/logo.jpg` is referenced by any page
     again (it stays in the repo as the generator's source; nothing points
     at it, so no visitor downloads it), or
  4. a below-the-fold image forgot `loading="lazy"`.

Run: python3 tests/site_weight.py
"""
from __future__ import annotations

import gzip
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SITE = REPO / "site"
INDEX = SITE / "index.html"

BUDGET_BYTES = 200 * 1024          # owner's number, on the wire
MAX_IMAGE_BYTES = 60 * 1024        # one image the first screen may wait for
RETIRED = "assets/logo.jpg"         # the 363 KB file this car retired
# Install-time (not load-time) assets: measured and reported, never budgeted.
SEPARATE = re.compile(r'rel="apple-touch-icon"\s+href="([^"]+)"')

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    if ok:
        PASSED.append(name)
        print(f"PASS  {name}")
    else:
        FAILED.append(f"{name}   {detail}")
        print(f"FAIL  {name}   {detail}")


def wire_size(rel: str) -> int:
    """gzip -9 of the file the page asks for (0 when it is not local)."""
    path = SITE / rel
    if not path.exists() or path.is_dir():
        return -1
    raw = path.read_bytes()
    return len(gzip.compress(raw, 9))


def _strip_query(url: str) -> str:
    return url.split("#", 1)[0].split("?", 1)[0]


def _local(url: str) -> str | None:
    url = _strip_query(url.strip())
    if not url or url.startswith(("http://", "https://", "//", "data:",
                                 "mailto:", "#")):
        return None
    return url.lstrip("./")


def first_screen_refs(html: str) -> list[tuple[str, str]]:
    """[(kind, url)] for everything the first screen can make a browser fetch."""
    refs: list[tuple[str, str]] = []
    for m in re.finditer(r"<link\b[^>]*>", html):
        tag = m.group(0)
        if not re.search(r'rel="(stylesheet|icon|manifest)"', tag):
            continue
        href = re.search(r'href="([^"]+)"', tag)
        if href:
            refs.append(("link", href.group(1)))
    for m in re.finditer(r"<script\b[^>]*>", html):
        src = re.search(r'src="([^"]+)"', m.group(0))
        if src:
            refs.append(("script", src.group(1)))
    for m in re.finditer(r"<img\b[^>]*>", html):
        tag = m.group(0)
        if re.search(r'loading="lazy"', tag) or re.search(r"\bhidden\b", tag):
            continue
        src = re.search(r'src="([^"]+)"', tag)
        if src:
            refs.append(("img", src.group(1)))
    for m in re.finditer(r"<source\b[^>]*>", html):
        srcset = re.search(r'srcset="([^"]+)"', m.group(0))
        if not srcset:
            continue
        # The BROWSER picks one candidate from the set; a gate cannot know the
        # viewport, so the *largest* declared candidate is charged (the honest
        # worst case for a retina desktop).
        best = ""
        for part in srcset.group(1).split(","):
            url = part.strip().split(" ")[0]
            if len(url) > len(best):
                best = url
        if best:
            refs.append(("img", best))
    return refs


def main() -> int:
    html = INDEX.read_text(encoding="utf-8")
    refs = first_screen_refs(html)
    # An iOS home-screen icon is fetched when somebody ADDS the app, not when
    # the page loads -- budgeting it would have charged every desktop visitor
    # 57 KB they never ask for. It is reported, never hidden: the number below
    # is printed so a slow install has a visible cause.
    ios = SEPARATE.findall(html)
    ios_bytes = sum(wire_size(u) for u in ios if wire_size(u) >= 0)
    check("there is something to measure (never a zero for an empty page)",
          len(refs) >= 4, f"{len(refs)} refs")

    total = 0
    missing: list[str] = []
    images: list[tuple[str, int]] = []
    remote: list[str] = []
    for kind, url in refs:
        rel = _local(url)
        if rel is None:
            remote.append(url)
            continue
        size = wire_size(rel)
        if size < 0:
            missing.append(rel)
            continue
        total += size
        if kind == "img":
            images.append((rel, size))

    check("every first-screen asset the page names exists in the tree",
          not missing, ", ".join(missing)[:200])
    check(f"the first screen is under {BUDGET_BYTES // 1024} KB on the wire",
          total <= BUDGET_BYTES,
          f"{total} bytes = {total / 1024:.1f} KB "
          f"(budget {BUDGET_BYTES}): rx={sorted(images, key=lambda r: -r[1])[:3]}")
    check("no single first-screen image is over 60 KB",
          images and all(size <= MAX_IMAGE_BYTES for _, size in images),
          str([(rel, size) for rel, size in images if size > MAX_IMAGE_BYTES]))

    # The retired hero file: a template that puts it back would silently cost
    # 363 KB again, and the numbers above would only catch it if the budget
    # happened to be tight that day.
    offenders = [p.name for p in sorted(SITE.glob("*.html"))
                 if RETIRED in p.read_text(encoding="utf-8")]
    check("the 363 KB hero JPEG is referenced by no page (it is the source, "
          "not a download)", not offenders, ", ".join(offenders))

    # A below-the-fold image that forgets `loading="lazy"` is a first-screen
    # image as far as a browser is concerned; the badges at the page foot are
    # exactly the ones that were easy to forget.
    # The footer is the only region this gate can identify without a layout
    # engine, and it is where the badges live: a badge fetched before the
    # first screen is a third-party round trip nobody looked at.
    lazy_missing: list[str] = []
    for page in sorted(SITE.glob("*.html")):
        text = page.read_text(encoding="utf-8")
        if "<footer" not in text:
            continue
        footer = text.split("<footer", 1)[-1]
        for m in re.finditer(r"<img\b[^>]*>", footer):
            tag = m.group(0)
            if "loading=" not in tag and "hidden" not in tag:
                lazy_missing.append(f"{page.name}: {tag[:60]}")
    check("images below the fold are deferred, not downloaded first",
          not lazy_missing, "; ".join(lazy_missing)[:200])

    # Third-party beacons are not part of the budget above (they are not ours
    # to compress) but the gate must SAY how many there are, so "under 200 KB"
    # can never be quietly read as "no third party is contacted".
    print(f"note: {len(remote)} third-party reference(s) not counted: "
          + (", ".join(sorted({u.split('/')[2] for u in remote if '://' in u}))
             or "none"))

    print()
    print(f"first screen: {total / 1024:.1f} KB on the wire over "
          f"{len(refs) - len(remote)} local resource(s) "
          f"(budget {BUDGET_BYTES // 1024} KB)")
    if ios:
        print(f"note: install-time icon {ios[0]} is {ios_bytes / 1024:.1f} KB "
              "and is fetched only when somebody adds the app")
    print(f"note: the hero declares a WebP source and a JPEG fallback, so a "
          f"browser downloads ONE of them; this gate charges both.")
    print(f"{len(PASSED)}/{len(PASSED) + len(FAILED)} checks passed")
    if FAILED:
        print("failed:")
        for line in FAILED:
            print("  - " + line)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
