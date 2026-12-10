# Tap targets and cut glyphs (car W-1)

The console is used from a phone as often as from a desk. At 390px the layout
was fine and the *aiming* was not: measured on 2026-12-10, **58 standalone
controls** were smaller than the 24×24 CSS px floor the accessibility
guideline (WCAG 2.5.8, AA) asks for, and one label was **cut in half** with no
ellipsis to say so.

## The measured offenders (before → after, 390px)

| Control | Before | After |
|---|---|---|
| `.model-chip-x` — the × that removes a model | **12.2 × 34** | 24 × 24 |
| `.model-chip-use` — "use this as the kernel model" | 73 × **14.4** | ≥24 tall |
| `.bk-box` — backup / evolution checkbox rows | 164 × **19.5** | ≥24 tall |
| `.tool-off-row` — the tool off-switch grid | 164 × **19.5** | ≥24 tall |
| `.ctl-row > input[type=checkbox]` — pipeline / voice toggles | 340 × **13** | 24 × 24 |
| `.ctl-row > input[type=range]` — announcement volume | 140 × **16** | 24 tall |
| `.ep-row` inputs — endpoint url / model / caps | 84 × **18–19** | ≥24 tall |
| `footer .foot-links a` — Website · Docs | 35 × **15** | ≥24 tall |
| `.help-row a` — documentation shortcuts | 133 × **19.5** | ≥24 tall |

Two rules govern the fix:

- **The effective target is the wrapping `<label>` when there is one.** A 15px
  checkbox inside a 164px label is a 164px target; growing the checkbox itself
  would not have helped anyone.
- **The phone layout grows, the desktop table does not.** Every rule lives
  inside `@media (max-width: 760px)`. A pointer wants density; a thumb wants
  clearance. The test pins both directions (a chip × must be 24px at 390 and
  stay under 24px wide at 1440).

## Cut glyphs

A box may clip **honestly** — an ellipsis says "there is more, open me". It
may not slice the last glyph in half, which reads as a rendering bug. Two
places did: the endpoint disclosure label (`.ep-adv > summary`, ~2px) and any
other `summary` that overflows. Both now end in an ellipsis; wrapping labels
are unaffected, because an ellipsis only paints when a line is cut.

## One contrast correction

`.pipe-stage-arrow` — the `→` between pipeline stages — was painted
`--line-solid` (#e2eaf3) on the paper ground: **1.16:1**, i.e. invisible. A
separator may be decoration; an arrow that says *then* is information, so it
now uses `--muted` (≥4.5:1, above the 3:1 that WCAG 1.4.11 asks for
non-text).

## Gates

`tests/frontend_touch4.py::test_tap_targets` (9 legs): a sweep of every view
at 390px (≥40 controls measured, so an empty page cannot pass), zero targets
under 24×24, zero elements clipped without an ellipsis, the chip × and its
label named individually, the arrow's contrast, the desktop box unchanged,
zh parity, zero page errors.

## Honest limits

- 24×24 is the **minimum**, not a comfort target: on a 390px screen a 24px
  control is tappable, not luxurious. Growing further would either wrap the
  dense settings rows or invent a second mobile layout.
- The sweep covers the console's own views. Dialog layers (command palette,
  alerts) are measured by their own suites, which already assert their target
  sizes.
- Colour and geometry are asserted, not *perceived*: a screenshot was reviewed
  by hand at 390 and 1440, but the gate is arithmetic.
