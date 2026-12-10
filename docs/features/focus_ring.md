# One ring, and a name for everything (car Z-1)

Two things a mouse user never notices and a keyboard or screen-reader user
cannot work without: knowing **where you are**, and knowing **what a control
is called**.

## The sweep, before

A Playwright audit tabbed through all eleven views at 1440 and 390 and recorded
what each of the **710 Tab-reachable controls** drew when focused:

| what it drew | count |
|---|---|
| the console's own 2px brand ring | 480 |
| Chromium's default `outline: auto 1px` | 94 |
| a glow (box-shadow) with no ring at all | 136 |

Nothing was invisible — but 230 of 710 (32%) made the keyboard user learn a
different affordance per widget: a browser default here, a soft glow there, the
house ring only where a class happened to be remembered. Three different
answers to one question.

## One ring

```css
:where(a, button, input, select, textarea, summary, [tabindex]):focus-visible {
  outline: 2px solid var(--brand-ink);
  outline-offset: 2px;
}
```

`:where()` keeps specificity at 0, so a component that genuinely needs its own
ring (the white toggle on a dark bar) still wins. The sixteen rules that had
been written as `outline: none` plus a border or glow lost only the `none` —
the border and glow stay, because they were styling, not a decision to *hide*
focus. The audit now reads **710 ring, 0 default, 0 glow-only**.

Text fields keep the accent border **and** gain the ring; `outline-offset: 1px`
keeps it tight so a 390px phone never grows a sideways scrollbar (measured: 0px
overflow with every control focused in turn).

## A name for everything

Same sweep, computing each control's accessible name the way HTML-AAM does
(`aria-label`, then `aria-labelledby`, then an associated `<label for>`, then a
wrapping label, then `placeholder`/`title`, then text). Before: **five controls
had no name at all** — a screen reader announced "button, pressed" and stopped.

| control | what it was | what it is now |
|---|---|---|
| `#soundToggle` | `<button class="toggle">` | named by the row's own label ("UI sound") |
| `#decToggle` | same | the row's label ("Decision endpoint (Jev)") |
| `#evoEnabled` | same | the row's label ("Loop enabled") |
| `#discToggle` | a lone `−` glyph | packed sentence + `aria-expanded` |
| `#evoBody` | `placeholder` only | packed `aria-label` |

The four switches are named by **the label a sighted user reads**, not by a
second hard-coded English string: the pass binds `aria-labelledby` to the row's
`<label>`, so switching to `zh` switches the announced name too (pinned by a
leg). It uses `aria-labelledby` rather than `for` on purpose — `for` on a switch
would also make the whole label *click* the switch, which is a louder promise
than naming it.

A name that erases itself is not a name: `#evoBody` was named by its
placeholder, which disappears the moment someone types. It has a real
`aria-label` now, and a leg types into the box and re-reads the name.

## Standing gates

- console UI **731** (700 at this car) (`test_focus_ring_and_names`, 55 legs; the
  contrast car AB-1 adds 14 more legs in `test_contrast_aa`): R1/R2 per view ×
  viewport (22 pairs) demand **zero** unnamed and **zero** bare controls —
  disabled controls are counted as skipped, never as a pass, because a disabled
  control cannot take focus and so owes no ring; R4 refuses a sweep that reached
  fewer than 700 controls (an empty page cannot pass); R5 requires
  `ring + skipped == total`; R6 names the five controls that had none; R7
  proves the switch's name **is** the visible label in `zh`; R8 proves the
  lesson box keeps its name after typing; R9 proves the glyph toggle states
  `aria-expanded` and keeps its name across the glyph flip; R10 proves a ring
  never adds sideways scroll at 390px.
- locale packs en + zh: `myc.discToggle`, `evo.bodyLabel`.

## What this car does NOT claim

- It does not claim WCAG conformance. Contrast (WCAG 1.4.3), target size
  (2.5.8, car W-1), and reflow (1.4.10, car S1) are separate cars with their own
  measurements; this one covers **2.4.7 focus visible** and **4.1.2 name, role,
  value** — and only for the controls the sweep can reach.
- The audit's name computation is a faithful approximation of HTML-AAM, not the
  browser's own accessibility tree; where they disagree, the browser wins and
  this gate would be wrong. It is deliberately conservative: it only *adds*
  names, and it never accepts an empty one.
- Screen-reader behaviour itself (NVDA/VoiceOver) is not automated here — the
  gate proves the name exists and is the right text, not how a given reader
  pronounces it.
