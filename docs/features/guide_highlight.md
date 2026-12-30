# Guide highlight — mark a target on screen without clicking

Guide highlight draws an outline or a ring around something on the actual
screen so a person can see where to look or click next. It only marks: it
never clicks, types, moves the pointer, focuses a window or takes a screenshot
of its own. The Desktop overlay is transparent and click-through, so the
desktop underneath stays fully usable while the mark is visible.

## What it does

- The console's **Eyes** card has a text box and two buttons: **HIGHLIGHT ON
  SCREEN** finds words visible on the current screenshot with local OCR
  (tesseract, if installed) and draws a box around them; **CLEAR HIGHLIGHT**
  removes it.
- From Telegram: `/computer guide <text>` highlights text found on screen,
  `/computer guide at <x> <y> [label]` draws a ring at a pixel point,
  `/computer guide box <x> <y> <w> <h> [label]` draws a box, and
  `/computer clear` removes the highlight. These are low-risk visual marks;
  they do not ask for the high-risk approval flow.
- HTTP: `POST /api/computer/guide` (Bearer) accepts `{text}` (OCR locate),
  `{x,y,w,h}` / `{box:{x,y,w,h}}` (pixel box) or `{point:{x,y}}` (pixel
  point), with optional `ttl` and `label`; `POST /api/computer/guide/clear`
  removes the mark; `GET /api/guide/active` is the tokenless loopback read the
  Desktop overlay polls (it returns only the active shape, never screen
  content or credentials).

## Where it lives

- `mycore/guide.py` — the state and pure geometry: atomic
  `<state>/computer/guide.json` write, TTL default 6 s clamped 2..30,
  labels collapsed/sanitized and bounded to 80 characters, normalized
  0..1 boxes/points, PNG size from the IHDR header, pixel-to-normalized
  helpers, tesseract TSV phrase lookup (`locate_text` groups words by line,
  searches spaced and compact text, unions matched word boxes), and
  `highlight_text` (uses the newest screenshot, or takes a fresh one when
  none exists; honest `GuideError` when tesseract or the phrase is missing).
- `web/server.py` — the GET/POST routes above; explicit bad input returns
  400 with the refusal sentence.
- `web/static/index.html` + `app.js` — the Eyes card input/buttons and their
  en/zh locale keys.
- `desktop/main.js` — the overlay window: transparent, frameless, focusable
  false, skip taskbar, `setIgnoreMouseEvents(true)`, spanning the union of
  displays, excluded from AiDog's own screenshots like the other windows. It
  polls `/api/guide/active` every 350 ms and renders a new event; expiry
  hides the window after the TTL.
- `desktop/app/guide.html` + `guide.js` — percentage-positioned outline/ring
  drawn with text-only labels (no HTML injection); the window is click-through
  and transparent (`pointer-events: none`).

## Rules it keeps

- **Never acts.** No mouse event, keyboard input, window activation or focus
  call exists in the guide lane. Marking is safe to allow without the
  high-risk approval gate.
- **One mark at a time.** A new highlight replaces the previous one; the state
  file is replaced atomically and expires on its own.
- **Honest absence.** OCR text highlight says plainly when tesseract is not
  installed (nothing is downloaded), when no screenshot exists yet, or when
  the phrase is not on screen. Pixel boxes/points require an existing
  screenshot so the normalized fractions refer to a real image.
- **No screen content leaves the machine.** Only the shape (box/point), a
  bounded label and the TTL cross the local loopback HTTP read face.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **6685/6685** ·
  `python3 tests/web_console_p3.py` → **1449/1449** ·
  `python3 tests/frontend_touch4.py` → **1536/1536** · locale packs **4143**
  keys per pack.

The lanes: core `guide:` (30 legs — PNG size, TSV locate incl. compact CJK,
normalized/px state, TTL/label bounds, expiry/clear, OCR locate and honest
refusals, `/computer` parse and service wiring); smoke +5 (tokenless read,
Bearer-gated writes, empty-text refusal, clear); frontend GL-1..GL-7 (Eyes card
controls, Bearer posts, results, zh labels); desktop +4 (overlay window
contract, click-through/capture exclusion, poll/expiry clock, text-only
renderer).


## Numbered screen annotations (SSOT Phase C, E-SKY-10)

`guide.annotate(items, ttl)` writes up to 12 normalized boxes as one
`annotations` event (each item `{box:{x,y,w,h}, label}` gets a 1-based
number); invalid boxes, empty lists and >12 items are refused. `active()`
accepts the annotations kind and rejects malformed/expired events. The
Guide overlay `renderGuide` now renders each box with a numbered label
(`1. Save`), replaces previous annotations on re-render and clears on
`clearGuide`. HTTP: Bearer `POST /api/computer/annotate {items, ttl?}`
returns `{ok:true, ...event}`. Tests: core `test_screen_annotations` and
frontend `test_annotations_overlay` AN-1/AN-2 (frontend gate 1536/1536).


### Annotations UI trigger (SSOT Phase C, E-SKY-10)

The Eyes card adds a small boxes textarea (`#compAnnotText`, one box per line
`x,y,w,h,label` with 0..1 coordinates) and **MARK BOXES** button; valid lines
post Bearer `{items}` to `/api/computer/annotate` and show "Marked N box(es)
on screen." Malformed/out-of-range lines are refused locally without posting.
Keys `comp.annot/annotPh/annotDone/annotBad` added (packs 4002). Frontend
`test_annotations_ui` AU-1…AU-5 (frontend gate 1536/1536).
