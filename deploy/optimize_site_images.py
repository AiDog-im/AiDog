#!/usr/bin/env python3
"""Regenerate the site's logo variants (car SITE-2).

Why this file exists: the front page used to download ONE 363 KB, 1192x1167
JPEG for every logo on it -- a 30px header mark, a 28px footer mark and the
408px hero plate all pointed at the same file. The hero needs 816px (2x for a
408px plate); a header mark needs 64px. Serving each at its own size is the
whole weight fix, and a generator (rather than hand-made files nobody can
reproduce) is how the numbers stay checkable.

Run:  python3 deploy/optimize_site_images.py [--force]

The SOURCE stays `site/assets/logo.jpg`; nothing on the site points at it, so a
visitor never downloads it. WebP is used for the hero (a `<picture>` with the
JPEG as fallback); the small marks stay JPEG so an old browser still draws a
logo instead of an empty box.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
ASSETS = REPO / "site" / "assets"
SOURCE = ASSETS / "logo.jpg"
FAVICON = ASSETS / "favicon.png"

# (name, long edge, format, quality) -- every size is chosen from a DISPLAYED
# size, not from a round number: the hero plate is min(440px, 100%) wide with
# 16px padding, so 408 CSS px (816 at 2x); the header/footer marks are 26-30
# CSS px (64 covers 3x of 21px and 2x of 32px).
#
# The JPEG is the FALLBACK and is deliberately the 1x size: a browser new
# enough to be retina also supports WebP, so the 816px file exists in WebP
# only. Charging a visitor twice (a 47 KB WebP *and* an 80 KB JPEG) would be
# the gate lying about what a browser downloads.
VARIANTS = (
    ("logo-816.webp", 816, "WEBP", 78),
    ("logo-408.webp", 408, "WEBP", 76),
    ("logo-408.jpg", 408, "JPEG", 82),
    ("logo-64.jpg", 64, "JPEG", 86),
)


def _scaled(im: Image.Image, edge: int) -> Image.Image:
    if im.width <= edge:
        return im
    height = max(1, round(im.height * edge / im.width))
    return im.resize((edge, height), Image.LANCZOS)


def main(argv: list[str]) -> int:
    force = "--force" in argv[1:]
    if not SOURCE.exists():
        print(f"missing source: {SOURCE}")
        return 2
    im = Image.open(SOURCE).convert("RGB")
    written = []
    for name, edge, fmt, quality in VARIANTS:
        out = ASSETS / name
        if out.exists() and not force:
            print(f"keep {name} ({out.stat().st_size} bytes)")
            continue
        pic = _scaled(im, edge)
        kwargs = {"quality": quality, "method": 6} if fmt == "WEBP" \
            else {"quality": quality, "optimize": True, "progressive": True}
        pic.save(out, fmt, **kwargs)
        written.append((name, pic.size, out.stat().st_size))
    # The favicon is 128x128 already; it was saved without optimisation (31 KB
    # for a 128px mark). Re-saving keeps the dimensions and the alpha-less RGB
    # mode a browser expects.
    if FAVICON.exists() and force:
        fav = Image.open(FAVICON)
        fav.save(FAVICON, "PNG", optimize=True)
        print(f"favicon.png {FAVICON.stat().st_size} bytes")
    for name, size, nbytes in written:
        print(f"wrote {name} {size[0]}x{size[1]} {nbytes} bytes")
    total = sum(p.stat().st_size for p in (ASSETS / v[0] for v in VARIANTS)
                if p.exists())
    print(f"variants total: {total} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
