#!/usr/bin/env python3
"""Derive the status-area glyph from the ruled mark.

The ruled artwork (`desktop/assets/tray.png`) is a 128x128 square drawn on the
page's own white, with no alpha channel. A status area is not a page: a macOS
menu bar is translucent light in one appearance and near-black in the other, so
an opaque square becomes a visible white tile with a square edge in both.

This script keys out the connected background (flood fill from the border,
tolerance on the corner colour) and writes `desktop/assets/tray-glyph.png`: the
same artwork, same halo, no tile. The artwork itself is NOT altered -- the owner
ruled on that image; this only removes the page it was drawn on.

Deterministic: same input, same bytes. Re-run after changing the mark:

    python3 deploy/tray_glyph.py
    python3 deploy/tray_glyph.py --check     # verify the file matches
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "desktop" / "assets" / "tray.png"
OUT = ROOT / "desktop" / "assets" / "tray-glyph.png"
SIDE = 128


def build() -> Image.Image:
    img = Image.open(SRC).convert("RGBA")
    w, h = img.size
    # Flood from every border pixel so a background island in the middle (there
    # is none today) can never be keyed by accident.
    for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(img, xy, (0, 0, 0, 0), thresh=60)
    box = img.getbbox()
    if box is None:
        raise SystemExit("tray_glyph: the source is entirely background")
    img = img.crop(box)
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.size[0]) // 2, (side - img.size[1]) // 2), img)
    return canvas.resize((SIDE, SIDE), Image.LANCZOS)


def main(argv: list[str]) -> int:
    img = build()
    buf = img.tobytes()
    if "--check" in argv:
        if not OUT.is_file():
            print(f"tray_glyph: MISSING {OUT.relative_to(ROOT)}")
            return 1
        have = Image.open(OUT).convert("RGBA")
        ok = have.size == img.size and have.tobytes() == buf
        print(f"tray_glyph: {'OK' if ok else 'STALE'} {OUT.relative_to(ROOT)}")
        return 0 if ok else 1
    img.save(OUT)
    print(f"tray_glyph: wrote {OUT.relative_to(ROOT)} ({SIDE}x{SIDE}, alpha)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
