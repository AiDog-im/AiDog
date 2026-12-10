# Contrast — the two numbers a console can actually promise

Car AB-1 (v0.5.158). WCAG 2.x asks for two different contrast measurements,
and the console now proves both from the rendered page instead of trusting a
palette comment.

| What | Where | Minimum | Measured |
|---|---|---|---|
| Text (1.4.3) | every element that owns a non-whitespace text node | 4.5:1 normal · 3:1 large (≥24px, or ≥18.66px at weight ≥700) | 2 546 elements over 11 views × 2 widths, 0 below the line |
| Placeholder text | the `::placeholder` pseudo of every visible field | 4.5:1 | 172 placeholders, worst 4.61:1 |
| Field boundary (1.4.11) | text-like `input`, `select`, `textarea` | 3:1 against the surface outside **and** the fill inside | 326 edges, worst 3.59:1 (outside) / 3.96:1 (inside) |
| Switch boundary (1.4.11) | `.toggle` track, pressed and unpressed | 3:1 | unpressed worst 3.96:1; pressed keeps its own `--blue` edge |

## What was actually broken

Every box the user types into was drawn with the card hairline
`rgba(165,183,202,.45)` — **1.35:1** on white. A white field on a white card
is a rectangle you cannot find without its border, and the border was a
whisper: 127 of them on the Settings view alone, plus the search box, the
cron target box, the chat composer and the whole password/backup group. The
`.toggle` switch had the same edge and carries no text to fall back on.

The fix is one token and one rule, not a repaint:

```css
--field-line: #6f8296;   /* 3.96 white · 3.85 paper · 3.71 --bg2 · 3.59 wash */
:is(input:not([type=checkbox]):not([type=radio]):not([type=range]):
    not([type=file]):not([type=hidden]), select, textarea) {
  border-color: var(--field-line);
}
.toggle:not([aria-pressed="true"]) { border-color: var(--field-line); }
```

The four `:not()`s put the rule's specificity past every per-view field rule
(`.ctl-row input[type=text]`, `.chat-model`, `.evo-input`, …), so a later
per-view rule cannot quietly outrank it. A **new** field that dodges the rule
turns the gate red rather than shipping invisible — the gate, not the
selector list, is the enforcement.

## Three exclusions, each counted

An exclusion nobody measures is how a gate goes hollow, so all three are
reported as counts (AB9 asserts the sets are non-empty):

| Excluded | Why | Today |
|---|---|---|
| `:disabled` / `aria-disabled` text | 1.4.3 exempts inactive components | 14 elements, counted as `skipped` — never as `pass` |
| text over `background-image` | a solid approximation would be a guess, not a measurement | 0 today, still counted (`unknown`) |
| controls whose own visible text identifies them (`button`, `summary`, `.sniff-seg-btn`) | the border is decoration; the label is the identification | 376 controls |
| native widgets (`checkbox`, `radio`, `range`, `file`) | the platform paints them, and it draws a visible box | 72 controls |

The local meter (`.bar-fill` vs its track, 1.1:1) stays as-is on purpose: the
value is printed as text right below it (`#agNum`), so the bar is a second
reading, never the only one.

## Measurement discipline

- **Rest, not a frame.** Sampling 260 ms after a view switch caught every
  card mid-fade (0.96 opacity) and reported 203 "failures" that do not exist
  at rest — including a primary button label at 3.67:1 that is 5.24:1 once
  the fade finishes. The audit emulates `prefers-reduced-motion: reduce` and
  waits 650 ms, so what it grades is the state a reader actually reads.
- **Computed colours, composited.** Every translucent ancestor (`opacity`,
  `rgba`) is alpha-composited until an opaque layer, so an 0.8-opacity grey
  is graded as the grey it renders, not the grey it was declared.
- **Reverse proof.** Every run injects one `#cccccc` text node and one
  1.35:1 bordered input; AB12 fails if the auditor stops catching them. A
  gate that can only pass is not a gate.

## Standing gates (v0.5.158)

- console UI **731/731** (700 at this car) — `tests/frontend_touch4.py::test_contrast_aa`, 14
  legs: AB1 measured >2 400 text elements · AB2 zero text below 4.5:1/3:1 ·
  AB3 unmeasurable counted · AB4 inactive counted as skipped · AB5 >200 field
  edges ≥3:1 both sides · AB6/AB7 switch edges · AB8 placeholders · AB9
  exclusions non-empty · AB10 `--field-line` itself measured · AB11 zero page
  errors · AB12 reverse proof · AB13 no sideways scroll at 1440/390.
- The same numbers are re-stated in `docs/features/focus_ring.md` (the
  console-UI gate total) and `docs/handover/HANDOVER.md` §3; `tests/
  docs_numbers.py` fails the build if those surfaces disagree.

## Honest limits

- AA is a floor, not a compliment. Text at exactly 4.5:1 is legal and hard
  to read on a phone in daylight; nothing here claims AAA.
- Transparent-over-photo surfaces cannot be graded (0 today). If a future
  car puts copy over an image, that text is `unknown`, and unknown is not
  `pass` — the count surfaces in the gate output.
- This car does not grade non-text graphics that carry meaning (sparkline
  strokes, status dots) beyond the two control boundaries named above; the
  dots also say their state in words next to them.
