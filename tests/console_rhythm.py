#!/usr/bin/env python3
"""One vertical scale inside every console card (car CONSOLE-RHYTHM).

The console's cards had grown **33 inline margins in six different sizes**
(6, 8, 10, 12, 14, 16) plus **five copies of the same dashed rule**. That is not
a rhythm, it is a list of one-off decisions: two cards sitting side by side
disagreed about how much air separates a heading from its body, and nobody could
say why 14 was right in one place and 12 in the next.

The scale is 0 / 8 / 12 / 16 / 24 and nothing else. This gate holds it:

  * every inline `margin-top` in `web/static/index.html` is a step on the scale
    (a seventh number fails here, with the number and the count);
  * a dashed rule is `.divider`, never an inline triple -- five copies of
    `margin-top/padding-top/border-top` is how the sixth copy gets it wrong;
  * `.divider` really declares those three things, so the class is not a name
    that paints nothing.

This is deliberately a *static* gate: the rhythm is a property of the markup and
the stylesheet, and the frontend lane already renders the console in a browser
for everything a browser can see.

    python3 tests/console_rhythm.py     (rc 0 = pass)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HTML = REPO / "web" / "static" / "index.html"
CSS = REPO / "web" / "static" / "style.css"
SCALE = {0, 8, 12, 16, 24}


def main() -> int:
    fails: list[str] = []
    html = HTML.read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")

    values = [int(v) for v in re.findall(r'style="[^"]*margin-top:\s*(\d+)px', html)]
    if not values:
        fails.append("no inline margin-top found at all -- this gate would pass on an empty file")
    off = sorted({v for v in values if v not in SCALE})
    if off:
        where = ", ".join(f"{v}px x{values.count(v)}" for v in off)
        fails.append(f"{len(off)} inline margin(s) off the 0/8/12/16/24 scale: {where}")

    dashed_inline = re.findall(r'style="[^"]*border-top:\s*1px\s+dashed', html)
    if dashed_inline:
        fails.append(f"{len(dashed_inline)} dashed rule(s) still written inline -- use .divider")

    if not re.search(r"\.divider\s*\{[^}]*margin-top:\s*12px", css):
        fails.append(".divider does not declare its 12px top margin")
    if not re.search(r"\.divider\s*\{[^}]*padding-top:\s*10px", css):
        fails.append(".divider does not declare its 10px of air under the rule")
    if not re.search(r"\.divider\s*\{[^}]*border-top:\s*1px\s+dashed", css):
        fails.append(".divider does not draw the rule it is named after")

    for f in fails:
        print("FAIL", f)
    print(f"PASS {len(values)} inline margins on the scale, "
          f"{html.count('class=\"divider\"')} dividers by name"
          if not fails else f"{len(fails)} problem(s)")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
