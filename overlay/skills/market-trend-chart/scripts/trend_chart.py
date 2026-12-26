#!/usr/bin/env python3
"""Render a public crypto market trend chart to PNG using stdlib only.

Data source: Binance spot public klines (no API key). Output is deterministic
for the same input and carries explicit source/time labels. English only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import struct
import sys
import urllib.request
import zlib
from pathlib import Path

INTERVALS = ("15m", "1h", "4h", "1d")
SYMBOL_RE = re.compile(r"^[A-Z0-9]{3,20}$")
API = "https://api.binance.com/api/v3/klines"

# 5x7 uppercase/digit font (rows are 5-bit patterns, MSB left)
FONT = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    " ": ("00000",) * 7,
    ".": ("00000", "00000", "00000", "00000", "00000", "00110", "00110"),
    ",": ("00000", "00000", "00000", "00000", "00110", "00100", "01000"),
    ":": ("00000", "00110", "00110", "00000", "00110", "00110", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
}


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


class Canvas:
    def __init__(self, w: int, h: int, bg: str = "#fcfcfa"):
        self.w, self.h = w, h
        self.px = bytearray(bytes(_rgb(bg)) * (w * h))

    def dot(self, x: int, y: int, color: tuple[int, int, int]) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(color)

    def rect(self, x: int, y: int, w: int, h: int,
             color: tuple[int, int, int]) -> None:
        for yy in range(max(0, y), min(self.h, y + h)):
            for xx in range(max(0, x), min(self.w, x + w)):
                self.dot(xx, yy, color)

    def line(self, x0: int, y0: int, x1: int, y1: int,
             color: tuple[int, int, int], width: int = 1) -> None:
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        while True:
            for ox in range(width):
                for oy in range(width):
                    self.dot(x0 + ox, y0 + oy, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy

    def text(self, x: int, y: int, text: str, color: tuple[int, int, int],
             scale: int = 2) -> None:
        for ch in text.upper():
            glyph = FONT.get(ch, FONT[" "])
            for row, bits in enumerate(glyph):
                for col, bit in enumerate(bits):
                    if bit == "1":
                        self.rect(x + col * scale, y + row * scale,
                                  scale, scale, color)
            x += 6 * scale

    def png(self) -> bytes:
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)
            raw.extend(self.px[y * stride:(y + 1) * stride])

        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff))

        ihdr = struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
                + chunk(b"IEND", b""))


def ema(values: list[float], period: int) -> list[float]:
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
    if al == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + ag / al)


def fetch_klines(symbol: str, interval: str, limit: int,
                 timeout: int = 20) -> list[list]:
    url = f"{API}?symbol={symbol}&interval={interval}&limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "AiDog/trend-chart"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except Exception as exc:  # noqa: BLE001 — honest error text for the model
        raise RuntimeError(f"market data fetch failed ({type(exc).__name__})") from None
    try:
        rows = json.loads(raw)
    except ValueError:
        raise RuntimeError("market data response was not JSON") from None
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("market data response was empty")
    out = []
    for row in rows:
        try:
            out.append([int(row[0]), float(row[1]), float(row[2]),
                        float(row[3]), float(row[4]), float(row[5])])
        except (TypeError, ValueError, IndexError):
            break
    if len(out) < 20:
        raise RuntimeError("market data response had too few bars")
    return out


def money(v: float) -> str:
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 100:
        return f"{v:,.1f}"
    return f"{v:,.2f}"


def render(rows: list[list], symbol: str, interval: str,
           source_label: str = "Binance spot") -> tuple[Canvas, dict]:
    closes = [r[4] for r in rows]
    lows = [r[3] for r in rows]
    highs = [r[2] for r in rows]
    e20 = ema(closes, 20) if len(closes) >= 20 else closes
    e50 = ema(closes, 50) if len(closes) >= 50 else closes
    r14 = rsi(closes)
    change = (closes[-1] - closes[0]) / closes[0] * 100.0 if closes[0] else 0.0
    stats = {
        "last_close": round(closes[-1], 2),
        "change_pct": round(change, 2),
        "ema20": round(e20[-1], 2),
        "ema50": round(e50[-1], 2),
        "rsi14": round(r14, 2),
        "high": round(max(highs), 2),
        "low": round(min(lows), 2),
        "bars": len(rows),
        "source": source_label,
        "last_open_time_utc": dt.datetime.fromtimestamp(
            rows[-1][0] / 1000.0, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
    }

    w, h = 1200, 720
    c = Canvas(w, h, "#fcfcfa")
    navy = _rgb("#001633")
    blue = _rgb("#2892ff")
    grid = _rgb("#e6ebf0")
    muted = _rgb("#5f738a")
    green = _rgb("#129b72")
    red = _rgb("#d9534f")

    left, right, top, bottom = 92, 1108, 156, 648
    lo, hi = min(lows), max(highs)
    pad = (hi - lo) * 0.06 or max(abs(hi) * 0.01, 1.0)
    ymin, ymax = lo - pad, hi + pad

    def x_at(i: int) -> int:
        return left + round(i * (right - left) / max(1, len(rows) - 1))

    def y_at(v: float) -> int:
        return bottom - round((v - ymin) * (bottom - top) / max(1e-9, ymax - ymin))

    # grid + y labels
    for k in range(6):
        gv = ymin + (ymax - ymin) * k / 5
        gy = y_at(gv)
        c.line(left, gy, right, gy, grid, 1)
        c.text(12, gy - 7, money(gv), muted, 2)
    for k in range(6):
        gx = left + round((right - left) * k / 5)
        c.line(gx, top, gx, bottom, grid, 1)
        idx = round((len(rows) - 1) * k / 5)
        ts = dt.datetime.fromtimestamp(rows[idx][0] / 1000.0,
                                       tz=dt.timezone.utc).strftime("%m-%d")
        offset = 60 if k == 0 else (30 if k == 5 else 18)
        c.text(gx - offset, bottom + 18, ts, muted, 2)

    # price area fill (light blue bars under the line)
    for i in range(0, len(rows), max(1, len(rows) // 120)):
        x = x_at(i)
        c.line(x, y_at(closes[i]), x, bottom, _rgb("#e8f3ff"), 1)

    # EMA20 muted line + main close line
    for i in range(1, len(rows)):
        c.line(x_at(i - 1), y_at(e20[i - 1]), x_at(i), y_at(e20[i]),
               _rgb("#f0a000"), 1)
    for i in range(1, len(rows)):
        c.line(x_at(i - 1), y_at(closes[i - 1]), x_at(i), y_at(closes[i]),
               blue, 2)
    # last point marker
    lx, ly = x_at(len(rows) - 1), y_at(closes[-1])
    for ox in range(-4, 5):
        for oy in range(-4, 5):
            if ox * ox + oy * oy <= 16:
                c.dot(lx + ox, ly + oy, red)

    # header
    c.text(40, 30, f"{symbol}  {interval}  {source_label}", navy, 3)
    sign = "+" if change >= 0 else ""
    c.text(40, 82,
           f"LAST {money(closes[-1])}   CHG {sign}{change:.2f}%/{len(rows)}B   "
           f"EMA20 {money(e20[-1])}   EMA50 {money(e50[-1])}   RSI14 {r14:.1f}",
           green if change >= 0 else red, 2)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    c.text(40, 116,
           f"LOW {money(lo)}  HIGH {money(hi)}  BARS {len(rows)}  "
           f"LAST BAR {stats['last_open_time_utc']} UTC  GENERATED {stamp}",
           muted, 2)

    # footer
    c.line(40, 676, 1160, 676, grid, 1)
    c.text(40, 690, "SOURCE: BINANCE SPOT KLINES (PUBLIC)  |  NOT INVESTMENT ADVICE",
           muted, 2)
    return c, stats


def main() -> int:
    ap = argparse.ArgumentParser(description="Public crypto market trend PNG")
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--interval", default="1h", choices=INTERVALS)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--out", default=None)
    ap.add_argument("--input-json", default=None,
                    help="offline fixture: list of klines rows (tests only)")
    ap.add_argument("--timeout", type=int, default=20)
    args = ap.parse_args()

    symbol = args.symbol.strip().upper()
    if not SYMBOL_RE.match(symbol):
        print("ERROR: symbol must match [A-Z0-9]{3,20}", file=sys.stderr)
        return 2
    if not 20 <= args.limit <= 1000:
        print("ERROR: limit must be in 20..1000", file=sys.stderr)
        return 2
    try:
        if args.input_json:
            rows = json.loads(Path(args.input_json).read_text(encoding="utf-8"))
            rows = [[int(r[0]), float(r[1]), float(r[2]), float(r[3]),
                     float(r[4]), float(r[5])] for r in rows]
            if len(rows) < 20:
                raise RuntimeError("fixture has too few bars")
        else:
            rows = fetch_klines(symbol, args.interval, args.limit, args.timeout)
    except Exception as exc:  # noqa: BLE001 — one honest line
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    out = args.out
    if not out:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        out = str(Path("data") / "market_snap" /
                  f"{symbol}_{args.interval}_{stamp}.png")
    outp = Path(out)
    try:
        outp.parent.mkdir(parents=True, exist_ok=True)
        canvas, stats = render(rows, symbol, args.interval)
        data = canvas.png()
        outp.write_bytes(data)
    except OSError as exc:
        print(f"ERROR: cannot write chart ({type(exc).__name__})", file=sys.stderr)
        return 2

    print(f"saved {outp} {len(data)} bytes")
    print(json.dumps(stats, sort_keys=True))
    print(f"NEXT: call send_file with path {outp} in this same turn")
    return 0


if __name__ == "__main__":
    sys.exit(main())
