# Announcements: what the console says out loud (car AE-1)

A console that only *draws* its state is silent to anyone using a screen
reader. Every claim this page makes is measured by
`tests/frontend_touch4.py::test_live_regions` (28 legs), run against the real
page in Chromium.

## The problem this car fixed

Three surfaces changed under the reader's fingers with nothing to hear:

1. **The chat turn.** A streamed answer arrives as one delta per token into
   `.chat-bubble`. Nothing in the transcript was a live region, so a finished
   answer, an empty answer and a classified failure all landed in silence.
2. **The takeover layer.** `#alertLayer` (the watchdog's urgent state and the
   unsaved-changes prompt) had no role, no label and never took focus: a
   keyboard user was told nothing and kept tabbing behind it.
3. **Action verdicts.** A credential check and a cron "test now" verdict are
   written into `div`/`span` lines created by JavaScript. A line created *with*
   text inside is not announced, and the verdict usually arrives on a later
   poll — after the click that started it.

## Design decisions

**The transcript is deliberately NOT a live region.** Making `#chatLog`
`aria-live="polite"` would read the whole answer out loud one fragment at a
time, which is worse than silence. The gate asserts the transcript carries no
`aria-live`, no `role`, no `aria-atomic` and no nested live region.

**One sentence per finished turn.** `#chatAnnounce` (`role="status"`,
`aria-atomic="true"`, sr-only) receives `chat.said` — "reply ready · {n}
characters" — with the count of the answer the server authored. An empty
answer is `chat.noOutput` ("(no output)"), never "0 characters".

**A named cause is assertive.** `#chatAlert` (`role="alert"`) receives the
*sentence* the server wrote (`meta.text`, already localized and classified).
The upstream `reason` phrase never reaches the reader — the gate injects one
and asserts it is absent.

**Repeat means repeat.** A region whose text does not change is silence, so
the writer clears the region first and sets the new text in a separate task.
The gate runs the same failure twice and asserts two notifications, and runs
the same successful answer twice and asserts the announcement fired again.

**One announcement channel per action.** `#actAnnounce` (`role="status"`,
sr-only) is set by exactly two writers: the credential check returning, and a
cron probe verdict that arrived on a later poll. The visible lines stay as
evidence you can read later — they are not live regions, so an action is never
read twice. The cron writer remembers each job's class and announces only a
*transition*, never the first paint (a page that announces eight old verdicts
on load is noise).

**The takeover layer is a dialog.** `#alertLayer` is `role="alertdialog"`
`aria-modal="true"`, labelled by `#alertTitle` and described by
`#alertReasons`. Focus moves in on open — the SAVE button for the unsaved
prompt, the box itself (`tabindex="-1"`) for an URGENT takeover, which carries
no actions — and focus returns to the element it came from when the layer
closes (Esc, a tap outside, SAVE, CANCEL).

**sr-only, not `hidden`.** A live region has to be in the accessibility tree to
be announced. `.sr-only` uses the clip-rect recipe: present, zero pixels wide.
The gate measures computed style (`display` is not `none`, box ≤ 1px).

## Verified behaviour (reverse-provable)

| Claim | Leg |
|---|---|
| three regions exist, correct roles, sr-only, empty on load | AE1 (6) |
| the transcript has no live semantics of its own | AE2 |
| a finished turn announces one sentence with the answer's size | AE3 |
| the same answer twice is announced twice | AE3 |
| an empty answer says "no output", not 0 characters | AE4 |
| a classified failure is assertive, quotes the sentence and the fix | AE5 |
| the upstream reason phrase never reaches the reader | AE5 |
| a failed turn does not also claim a reply is ready | AE5 |
| a repeated identical failure is announced again | AE6 |
| the visible verdict line is not a live region | AE7 |
| a credential verdict is announced once, matching the row | AE7 |
| the first paint of old cron verdicts announces nothing | AE8 |
| a cron verdict that arrives later is announced, in the row's words | AE8 |
| the layer is a labelled modal dialog, box focusable | AE10 |
| focus moves to the primary action on open, returns on Esc | AE10 |

## Constraints (for the next car)

- Never put `aria-live` on `#chatLog`, `.chat-row` or `.chat-bubble`.
- A new announced sentence needs an `en` + `zh` key in both packs; the region
  text is localized at write time, so a language switch only affects the next
  announcement.
- Any new action surface that finishes asynchronously should write its verdict
  into `#actAnnounce` (one place), not mark the visible line live.
- `chat.said` carries a count of characters, not tokens and not words: it is
  the same string the bubble holds.

## Standing gates

Console smoke **1028/1028**. Frontend touch **780/780** (28 announcement legs, 16 field-mark legs).
Locale packs **2591** keys (`en` + `zh`). Capability documents **75**.

## A refusal lands on the field (car AF-1)

A save is all-or-nothing and the server's `details` name settings **keys**
(`mycore.base_url: must start with http://`). Showing that sentence in one
status row is not enough: a screen-reader user tabbing to the offending input
hears nothing about the error.

`FIELD_ERROR_KEYS` is the only place a key becomes a control. A detail whose
key has a visible control marks it:

- `aria-invalid="true"` — the state, announced as a state, not as a colour;
- `aria-describedby="saveState"` — the row that already carries the server's
  sentence verbatim (it is `role="status"`, so it was announced when it
  arrived; now it is also reachable from the field).
- the previous `aria-describedby` (if any) is remembered and restored.

Rules the gate enforces:

| Claim | Leg |
|---|---|
| nothing is marked before anything was refused | AF1 |
| a refused key marks exactly the control that owns it | AF1 |
| the mark points at the sentence, which is the server's own | AF1 |
| a key with no visible control marks nothing | AF1 |
| the first keystroke lifts the mark | AF1 |
| a successful save clears every mark | AF1 |
| a URL the page itself rejects is marked AND sends no request | AF1 |
| the mark changes neither width nor height | AF1 |
| the marked edge clears 3:1 (WCAG 1.4.11) | AF1 |
| the mark is language-independent (a key, not a sentence) | AF1 |

A new control that a refusal should be able to mark needs one row in
`FIELD_ERROR_KEYS`; the key must match as a whole token, so `mycore.model`
never matches `mycore.model_x`.
