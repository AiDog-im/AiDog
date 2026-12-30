"""mycore.qr — a QR code encoder in the standard library (car F5).

Why this module exists: a pairing line (`aidog:v1:pair:…`) is meant to be
scanned, but the product's privacy rule forbids one thing absolutely — the
invitation must NEVER be handed to a QR service. A renderer that calls an
HTTP endpoint would ship an address, a public key and a host hint to a third
party for every pairing. So the encoder lives here, in ~400 lines of stdlib
code, and it speaks to no socket at all (the F5 test walks the AST to keep
that true).

What it does, exactly and only:
  * byte mode (the invitation is ASCII), error correction level **M**
    (~15 % of the symbol recoverable), versions **1–16** (21x21 to 81x81
    modules — 453 data bytes at V16-M, more than any legal invitation);
  * the version is the SMALLEST that fits, never a silent truncation: a
    payload that does not fit answers `QrError("too_long")`, and the caller
    prints the text line instead;
  * the mask is chosen by the four penalty rules of ISO/IEC 18004 §8.8.2
    (lowest score wins, ties to the lowest pattern index). Any mask decodes
    — the format information carries the choice — so this is a legibility
    choice, never a correctness one;
  * `rows()` returns the module matrix as strings of "0"/"1" (1 = dark), and
    `png()` turns one into a real image for the Telegram leg, so the console
    and the bot render the SAME bits.

Correctness: pinned against an independent implementation at authoring time
(`python-qrcode`, development only — never a runtime dependency) by comparing
the full matrix for EVERY mask 0–7 across payload sizes and all sixteen
versions. Two frozen golden matrices live in the test suite, so the gate
still proves data encoding, Reed–Solomon, interleaving, placement, format and
version information without that dev-time library present.

Honest limits: byte mode only (no numeric/alphanumeric/kanji compaction, so a
digit-only payload is a little larger than it could be); ECC level M only;
no structured append, no Micro QR, no ECI. All of that is more surface than a
pairing line needs.
"""
from __future__ import annotations

import struct
import zlib

MODE_BYTE = 0b0100
ECC_BITS_M = 0b00          # the two format-information bits for level M
MAX_VERSION = 16
ECC_LEVEL = "M"

# How many codewords a block carries, and how many of them are data.
# (total codewords per block, data codewords per block, block count), one or
# two groups per version — ISO/IEC 18004 table 9, level M, versions 1..16.
BLOCKS_M = {
    1: ((26, 16, 1),),
    2: ((44, 28, 1),),
    3: ((70, 44, 1),),
    4: ((50, 32, 2),),
    5: ((67, 43, 2),),
    6: ((43, 27, 4),),
    7: ((49, 31, 4),),
    8: ((60, 38, 2), (61, 39, 2)),
    9: ((58, 36, 3), (59, 37, 2)),
    10: ((69, 43, 4), (70, 44, 1)),
    11: ((80, 50, 1), (81, 51, 4)),
    12: ((58, 36, 6), (59, 37, 2)),
    13: ((59, 37, 8), (60, 38, 1)),
    14: ((64, 40, 4), (65, 41, 5)),
    15: ((65, 41, 5), (66, 42, 5)),
    16: ((73, 45, 7), (74, 46, 3)),
}

# Alignment pattern centres (ISO/IEC 18004 annex E). Empty at V1.
ALIGN = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
    11: (6, 30, 54),
    12: (6, 32, 58),
    13: (6, 34, 62),
    14: (6, 26, 46, 66),
    15: (6, 26, 48, 70),
    16: (6, 26, 50, 74),
}


class QrError(ValueError):
    """A refused payload. The word is the whole message (never bounds-echo)."""


# --------------------------------------------------------------- GF(256) ---
def _gf_tables() -> tuple[list[int], list[int]]:
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D          # x^8 + x^4 + x^3 + x^2 + 1
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_GF_EXP, _GF_LOG = _gf_tables()


def _mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


_GEN_CACHE: dict[int, list[int]] = {}


def _generator(n: int) -> list[int]:
    """The Reed–Solomon generator polynomial of degree n, high term first."""
    hit = _GEN_CACHE.get(n)
    if hit is not None:
        return hit
    poly = [1]
    for i in range(n):
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff                     # x * poly[j]
            nxt[j + 1] ^= _mul(coeff, _GF_EXP[i])   # a^i * poly[j]
        poly = nxt
    _GEN_CACHE[n] = poly
    return poly


def _ecc(data: list[int], n: int) -> list[int]:
    """n error-correction codewords for one block (remainder of x^n·data)."""
    gen = _generator(n)
    rem = [0] * n
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for i in range(n):
                rem[i] ^= _mul(gen[i + 1], factor)
    return rem


# ------------------------------------------------------------- capacity ---
def _data_codewords(version: int) -> int:
    return sum(data * count for (_total, data, count) in BLOCKS_M[version])


def _count_bits(version: int) -> int:
    return 8 if version <= 9 else 16


def capacity(version: int) -> int:
    """How many payload BYTES fit at this version, level M, byte mode."""
    if version not in BLOCKS_M:
        raise QrError("bad_version")
    # mode 4 bits + the character count, both out of the data codewords.
    return (_data_codewords(version) * 8 - 4 - _count_bits(version)) // 8


def version_for(nbytes: int) -> int:
    for v in range(1, MAX_VERSION + 1):
        if capacity(v) >= nbytes:
            return v
    raise QrError("too_long")


# --------------------------------------------------------------- payload ---
def _codewords(payload: bytes, version: int) -> list[int]:
    """Mode + count + payload + terminator + pad bytes (the data half)."""
    bits: list[int] = []

    def push(value: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((value >> shift) & 1)

    push(MODE_BYTE, 4)
    push(len(payload), _count_bits(version))
    for byte in payload:
        push(byte, 8)
    room = _data_codewords(version) * 8 - len(bits)
    push(0, min(4, room))                       # terminator, never negative
    while len(bits) % 8:
        bits.append(0)
    words = [int("".join(str(b) for b in bits[i:i + 8]), 2)
             for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    n = 0
    while len(words) < _data_codewords(version):
        words.append(pad[n % 2])
        n += 1
    return words


def _interleave(words: list[int], version: int) -> list[int]:
    blocks: list[tuple[list[int], list[int]]] = []
    at = 0
    for total, data, count in BLOCKS_M[version]:
        for _ in range(count):
            body = words[at:at + data]
            at += data
            blocks.append((body, _ecc(body, total - data)))
    out: list[int] = []
    widest = max(len(body) for body, _ in blocks)
    for i in range(widest):
        for body, _ in blocks:
            if i < len(body):
                out.append(body[i])
    ecc_n = max(len(par) for _, par in blocks)
    for i in range(ecc_n):
        for _, par in blocks:
            if i < len(par):
                out.append(par[i])
    return out


# ---------------------------------------------------------------- matrix ---
def _finder(mods, func, size: int, row: int, col: int) -> None:
    for r in range(-1, 8):
        if row + r <= -1 or row + r >= size:
            continue
        for c in range(-1, 8):
            if col + c <= -1 or col + c >= size:
                continue
            dark = ((0 <= r <= 6 and c in (0, 6))
                    or (r in (0, 6) and 0 <= c <= 6)
                    or (2 <= r <= 4 and 2 <= c <= 4))
            mods[row + r][col + c] = 1 if dark else 0
            func[row + r][col + c] = True


def _alignment(mods, func, size: int, row: int, col: int) -> None:
    for r in range(-2, 3):
        for c in range(-2, 3):
            dark = max(abs(r), abs(c)) != 1
            mods[row + r][col + c] = 1 if dark else 0
            func[row + r][col + c] = True


def _timing(mods, func, size: int) -> None:
    for i in range(size):
        dark = 1 if i % 2 == 0 else 0
        if not func[6][i]:
            mods[6][i] = dark
            func[6][i] = True
        if not func[i][6]:
            mods[i][6] = dark
            func[i][6] = True


def _format_bits(mask: int) -> int:
    data = (ECC_BITS_M << 3) | mask
    rem = data << 10
    while rem.bit_length() - 1 >= 10:
        rem ^= 0x537 << (rem.bit_length() - 11)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version << 12
    while rem.bit_length() - 1 >= 12:
        rem ^= 0x1F25 << (rem.bit_length() - 13)
    return (version << 12) | rem


def _place_format(mods, func, size: int, mask: int) -> None:
    bits = _format_bits(mask)
    for i in range(15):
        bit = (bits >> i) & 1
        if i < 6:
            row, col = i, 8
        elif i < 8:
            row, col = i + 1, 8
        else:
            row, col = size - 15 + i, 8
        mods[row][col] = bit
        func[row][col] = True
    for i in range(15):
        bit = (bits >> i) & 1
        if i < 8:
            row, col = 8, size - i - 1
        elif i == 8:
            row, col = 8, 7
        else:
            row, col = 8, 14 - i
        mods[row][col] = bit
        func[row][col] = True
    mods[size - 8][8] = 1                       # the always-dark module
    func[size - 8][8] = True


def _place_version(mods, func, size: int, version: int) -> None:
    if version < 7:
        return
    bits = _version_bits(version)
    for i in range(18):
        bit = (bits >> i) & 1
        row, col = i // 3, i % 3 + size - 11
        mods[row][col] = bit
        func[row][col] = True
        row, col = i % 3 + size - 11, i // 3
        mods[row][col] = bit
        func[row][col] = True


def _place_data(mods, func, size: int, words: list[int]) -> None:
    bits = [(word >> shift) & 1 for word in words for shift in range(7, -1, -1)]
    at = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:                            # skip the vertical timing line
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for c in (col, col - 1):
                if func[row][c]:
                    continue
                mods[row][c] = bits[at] if at < len(bits) else 0
                at += 1
        upward = not upward
        col -= 2


MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)


def _penalty(grid: list[list[int]], size: int) -> int:
    score = 0
    # Rule 1 — runs of five or more same-colour modules.
    for line in list(grid) + [[grid[r][c] for r in range(size)]
                              for c in range(size)]:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2 — 2x2 blocks of one colour.
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r + 1][c] == grid[r][c + 1] == grid[r + 1][c + 1]:
                score += 3
    # Rule 3 — a finder-like pattern (either orientation) inside the symbol.
    for line in list(grid) + [[grid[r][c] for r in range(size)]
                              for c in range(size)]:
        for i in range(size - 10):
            window = line[i:i + 11]
            if window[:7] == [1, 0, 1, 1, 1, 0, 1]:
                if window[7:] == [0, 0, 0, 0]:
                    score += 40
            elif window[:4] == [0, 0, 0, 0]:
                if window[4:] == [1, 0, 1, 1, 1, 0, 1]:
                    score += 40
    # Rule 4 — the dark/light balance.
    dark = sum(sum(row) for row in grid)
    percent = dark * 100 // (size * size)
    score += 10 * (abs(percent - 50) // 5)
    return score


def _masked(mods, func, size: int, mask: int) -> list[list[int]]:
    """One masked copy of the symbol (format information written for it)."""
    grid = [row[:] for row in mods]
    test = MASKS[mask]
    for r in range(size):
        for c in range(size):
            if not func[r][c] and test(r, c):
                grid[r][c] ^= 1
    _place_format(grid, func, size, mask)
    return grid


def _grid_for(payload: bytes, version: int,
              mask: int | None = None) -> tuple[int, list[list[int]]]:
    """The symbol's modules. `mask` forces one pattern (verification only);
    None picks the lowest-penalty one. Returns (mask, grid)."""
    size = 17 + 4 * version
    mods = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]
    for row, col in ((0, 0), (0, size - 7), (size - 7, 0)):
        _finder(mods, func, size, row, col)
    _timing(mods, func, size)
    spots = ALIGN[version]
    last = len(spots) - 1
    for i, row in enumerate(spots):
        for j, col in enumerate(spots):
            if (i, j) in ((0, 0), (0, last), (last, 0)):
                continue                                    # finder corners
            _alignment(mods, func, size, row, col)
    _place_version(mods, func, size, version)
    # Reserve BOTH format-information copies before any data bit lands:
    # row 8 cols 0..8 and col 8 rows 0..8, then the eight cells at the far
    # end of each (the second copy), which includes the always-dark module.
    for i in range(9):
        func[8][i] = True
        func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        func[size - 1 - i][8] = True
    mods[size - 8][8] = 1
    words = _interleave(_codewords(payload, version), version)
    _place_data(mods, func, size, words)
    if mask is not None:
        if not isinstance(mask, int) or isinstance(mask, bool) or mask not in range(8):
            raise QrError("bad_mask")
        return mask, _masked(mods, func, size, mask)
    best = None
    for candidate in range(8):
        grid = _masked(mods, func, size, candidate)
        score = _penalty(grid, size)
        if best is None or score < best[0]:
            best = (score, candidate, grid)
    assert best is not None
    _score, chosen, grid = best
    return chosen, grid


def encode(text, *, version: int | None = None) -> dict:
    """One payload -> one symbol. Refusals carry one word and no echo."""
    if isinstance(text, str):
        try:
            payload = text.encode("utf-8")
        except UnicodeEncodeError:
            raise QrError("bad_text") from None
    elif isinstance(text, (bytes, bytearray)):
        payload = bytes(text)
    else:
        raise QrError("bad_text")
    if not payload:
        raise QrError("empty")
    if version is None:
        version = version_for(len(payload))
    elif not isinstance(version, int) or isinstance(version, bool):
        raise QrError("bad_version")
    elif version not in BLOCKS_M:
        raise QrError("bad_version")
    elif len(payload) > capacity(version):
        raise QrError("too_long")
    chosen, grid = _grid_for(payload, version)
    return {
        "version": version,
        "size": 17 + 4 * version,
        "mask": chosen,
        "rows": ["".join("1" if bit else "0" for bit in row) for row in grid],
    }


def rows_to_grid(rows: list) -> list[list[int]]:
    """Validate a row list that arrived as JSON (the console only forwards)."""
    if not isinstance(rows, list) or not rows:
        raise QrError("bad_rows")
    out = []
    width = None
    for line in rows:
        if not isinstance(line, str) or not line:
            raise QrError("bad_rows")
        if width is None:
            width = len(line)
        if len(line) != width or set(line) - {"0", "1"}:
            raise QrError("bad_rows")
        out.append([1 if ch == "1" else 0 for ch in line])
    if width != len(out):
        raise QrError("bad_rows")
    return out


def png(symbol: dict, *, scale: int = 8, border: int = 4) -> bytes:
    """The same bits as an 8-bit greyscale PNG (Telegram's photo leg)."""
    if not isinstance(scale, int) or isinstance(scale, bool) or scale < 1 \
            or scale > 32:
        raise QrError("bad_scale")
    if not isinstance(border, int) or isinstance(border, bool) \
            or border < 0 or border > 16:
        raise QrError("bad_border")
    grid = rows_to_grid(symbol.get("rows") if isinstance(symbol, dict) else None)
    size = len(grid)
    span = (size + 2 * border) * scale
    white = b"\xff" * span
    body = bytearray()
    for _ in range(border * scale):
        body += b"\x00" + white
    for row in grid:
        line = bytearray()
        line += b"\x00" * (border * scale)
        for bit in row:
            line += (b"\x00" if bit else b"\xff") * scale
        line += b"\xff" * (border * scale)
        for _ in range(scale):
            body += b"\x00" + bytes(line)
    for _ in range(border * scale):
        body += b"\x00" + white

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", span, span, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(body), 9))
            + chunk(b"IEND", b""))


def svg(text, *, scale: int = 6, border: int = 4) -> str:
    """The same symbol as a self-contained inline SVG (console enrollment QR).

    Only rect elements and numbers are emitted — no payload text, no script.
    """
    if not isinstance(scale, int) or isinstance(scale, bool) or scale < 1 \
            or scale > 32:
        raise QrError("bad_scale")
    if not isinstance(border, int) or isinstance(border, bool) \
            or border < 0 or border > 16:
        raise QrError("bad_border")
    symbol = encode(text)
    grid = rows_to_grid(symbol.get("rows"))
    size = len(grid)
    span = size + 2 * border
    rects = []
    for r, row in enumerate(grid):
        for c, bit in enumerate(row):
            if bit:
                rects.append(f'<rect x="{c + border}" y="{r + border}" width="1" height="1"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {span} {span}" '
        f'role="img" aria-label="QR code" shape-rendering="crispEdges" '
        f'width="{span * scale}" height="{span * scale}">'
        f'<rect width="{span}" height="{span}" fill="#fff"/>'
        f'<g fill="#001633">{"".join(rects)}</g></svg>'
    )
