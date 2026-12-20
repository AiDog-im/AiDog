# The routing slots — the same question, the cheapest mind that can answer it

Car V-3 (release 0.5.181). Source of the requirement: the prior art survey's
V-3 row (`docs/research/violoop_competitive_survey.md`, owner-only vault — not
shipped), which described a router that sorts a question into a small local
model or a frontier one and reports the token bill it saved. The same survey
carried the warning this car is built around: **a router that spends a model
call to decide which model to use has already lost the argument.**

## What it decides, in the owner's words

1. You send something. Before the first token is spent, one of three slots is
   chosen: **the cheap model you named**, **the model you configured**, or
   **that same model with its thinking raised**.
2. The choice is made from facts the turn already has — how many characters
   you typed, whether an attachment rode along, whether there is a code fence,
   how long this conversation already is, whether you asked for care in words
   ("think it through"), and whether this *shape* of question came back last
   time. Nothing else, and **no second model call**.
3. The order of the rules is the whole policy, and it is fixed: asking for
   care wins over length, an obvious cost driver wins over cheapness, and a
   shape that came back wins over cheapness. The cheap slot is therefore the
   **last** possibility, never the default.
4. If you come back on the same question — a re-ask, a reworded re-send, an
   edited message, or a turn that died — that *shape* stops being routed to
   the cheap slot until ten clean turns have passed since the last comeback.
   The memory is one counter, not a model judgement about your words.
5. What the cheap slot saved is **not known yet**, and the card says exactly
   that. A number for "what the capable model would have spent on these same
   words" would be an invention — the machine never ran that model on them.
   What it *did* spend is reported, because that is a fact.

## The three slots, as shipped

| Slot | Model | Thinking | What it needs | When it answers |
|---|---|---|---|---|
| `instant` | the cheap model you named | as configured | `route.cheap_model` — **empty on a fresh install** | short, plain, first-time-or-short-conversation, not asked for care, this shape has not come back |
| `standard` | the model you configured | as configured | nothing | an attachment, a code block, a paragraph, a long conversation, a shape that came back, or **no cheap model named** |
| `deep` | the model you configured | raised (`high` by default) | an endpoint that already accepts a reasoning setting | you asked for care in words, or the caller flags the turn as hard |

The order is an order of **cost**, not a measurement: nothing in `SLOTS` may
be reordered to make a number look better.

## Surfaces

- `mycore/route.py` — the DECISION half, pure: `settings_block` /
  `live_settings` / `armed`, `shape_of` / `shape_parts` / `count_blocks`,
  `clean_cues` / `deep_cue` / `same_question`, `normalise` / `load` / `save`,
  `shape_avoided` / `record` / `forget`, `choose`, `slots_report` / `summary`
  / `export_rows`. No clock inside a decision (the caller passes `now`), no
  file inside `choose`, no network, no locale, and no model client at all.
- `mycore/tools.py` — the agent's one write path: the `route` tool
  (`action: choose | record`) with `route` in `KNOWN_TOOL_NAMES` (34 tools).
- `web/server.py` — `GET /api/route` (tokenless, read-only: `armed`, `why`,
  `config_error`, the three slots with their own counts, the routed shapes,
  what the cheap slot really answered, and the honest `saved`). There is
  **no** write route: `POST /api/route` is 404/405, because the ledger belongs
  to the turn that was actually routed.
- The turn itself — `route_begin_turn()` before the first token (settles the
  *previous* turn's row and decides this one), `route_finish_turn()` after it
  (records only how it ended; the verdict belongs to the next turn, because an
  answer cannot know whether it was enough). A turn answered from local facts
  makes no model call, so it settles no row either.
- `web/static/index.html` + `app.js` — `#routeCard` on the settings wall
  (`data-setgroup="general"`, an Advanced card): the three slots, what the
  cheap slot answered, the routed shapes, one status line, and **one control:
  copy** — the settings line that names a cheap model. The product never
  guesses which second model you own, so it does not offer a picker.

## The file it keeps

| File | Written by | Holds |
|---|---|---|
| `<state>/route.json` | the turn (through `route.record`) and the `route` tool | per shape code: the four facts it encodes, `clean` (clean turns since the last comeback), and per slot `turns` / `in` / `out` / `esc` |

Written atomically (`<file>.tmp` → `os.replace`), `0700` directory, `0600`
file. **No message text, ever.** A shape is four characters — `s|m|l` length
band, `a|-` attachment, `c|-` code fence, `f|r` first-or-later turn — so two
different questions of the same shape are the same measurement. The grammar
allows exactly 24 codes, which bounds the file by construction
(`MAX_SHAPES = 32` is the ceiling, never reachable through the grammar), and a
corrupt file reads as an empty ledger instead of taking a turn down.

## The rules, and why they are the rules

- **No extra model call.** `choose()` reads characters and counters. A lane-level
  source scan proves the module holds no HTTP client, no socket and no model
  call, so "routing is free" is a fact about the code, not a promise.
- **No cheap model, no cheap slot.** With `cheap_model` empty the decision is
  `standard` with the reason `no-cheaper-model`, and both the card and the tool
  say so in words. A saving of zero is a lie that looks like a measurement.
- **`None` is not `0`.** An unused slot reports `rate: null`; a slot that
  answered with no comeback reports `0.0`. "Never tried" and "tried and it
  failed" are different sentences.
- **The deep slot cannot invent a parameter.** It raises
  `extra_body["reasoning_effort"]` only when the configured model already
  carried one — sending an unknown parameter to an endpoint that never
  accepted it would turn a saving into a 400.
- **A comeback is a fact, not an opinion.** `same_question()` compares word
  sets (identical after normalisation, or ≥60% of the smaller message with at
  least three words on both sides); short messages are compared exactly,
  because "yes" and "no" have no overlap to measure.
- **The owner can take the memory back.** `forget()` drops a shape; the tool
  refuses a record whose shape is not a shape, whose slot does not exist, or
  whose `escalated` is not a boolean — refusing by name, changing nothing.

## Settings

```json
"route": {"enabled": true, "cheap_model": "", "deep_thinking": "high"}
```

`enabled` ships `true` and `cheap_model` ships **empty**, which makes the car
**inert by construction**: until you name a second model, every turn spends
exactly what it spent before. `deep_thinking` is one of `low|medium|high`. An
unknown key inside the block is a refusal (400 with `unknown route key: …`), a
non-boolean switch is refused (`route.enabled must be true|false`), and a model
id that is not a model id is refused rather than truncated.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5912/5912** ·
  `python3 tests/web_console_p3.py` → **1283/1283** ·
  `python3 tests/frontend_touch4.py` → **1364/1364** · locale packs **3353**
  keys per pack.

The lanes: core `route:` (129 legs — the three slots and their order, the
settings grammar, the shape grammar and its inverse, cues as phrases from both
packs, every branch of the rule order, the comeback test, the ledger's
refusals and bounds, the 0600/0700 atomic file, the honest `saved`, purity by
source scan, the tool as the only writer, the console as a reader, and the
words in both packs); smoke +18 (the tokenless read, `null` instead of 0, no
write route for POST/PUT/DELETE, and the settings grammar through HTTP);
frontend V3-1…V3-18 (the card in a real browser, en and zh: a used slot says
how many turns answered and how many came back, an unused one says so, the
money answer is a sentence about not knowing, a routed shape is described in
words, the only control is copy, and reading never writes).

## Not in this car

- No automatic model *selection* from a catalog: the cheap model is the one you
  named, and the deep slot reuses your own model with its thinking raised.
- No spoken summary of the saving: the card states what it spent and what it
  cannot know, and `export_rows()` returns plain data so a later car can sign a
  routing policy as a skill without changing what is measured here.
- No cross-machine sharing: the ledger is this machine's own record.
