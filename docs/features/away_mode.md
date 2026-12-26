# Away mode — the result reaches the phone when nobody is watching

Car V-4 (release 0.5.181). Source of the requirement: the prior art survey's
V-4 row (`docs/research/violoop_competitive_survey.md`, owner-only vault — not
shipped), which named the one thing this product could not do: a run that
finishes after the owner walks away from the screen writes into a tab nobody is
looking at, and an approval that is waiting sits on a card nobody sees until
they come back.

## What happens, in the owner's words

1. You ask for something, then leave the room (lock the screen, hide the
   window, close the tab — the console cannot tell these apart, and it does not
   try).
2. The turn finishes. Because no window said "I am here" recently, the console
   records ONE event for that turn instead of only painting it.
3. The chat service reads that event on its ordinary poll tick and speaks it to
   your phone: the answer, or "waiting for your decision: 2" with the two
   changes named and `Approve` / `Reject` under them.
4. You press a button. The press becomes the SAME approval call the console's
   own card makes, so the two surfaces can never disagree about what is
   allowed. The message then says what happened.
5. You come back and look at the console. Nothing is pushed while a window is
   present, so the phone is never a second copy of the screen you are reading.

## Surfaces

- `mycore/away.py` — the policy half, pure and tiny: `settings_block`,
  `presence_prune` / `presence_update` / `audience`, `decide`, `make_event`,
  the two stores, `press_data` / `parse_press` / `press_path` / `apply_press`,
  `summary`. No clock, no file and no network inside `decide()`; the caller
  gathers the facts.
- `web/server.py` — the WITNESS half: `GET /api/away` (counts only, tokenless),
  `POST /api/away` (one window's word, Bearer-gated), `_away_note_turn` (one
  event per finished turn nobody watched — file write only, the `done` frame
  never waits for a network leg), the `away` settings block, and the local
  plan snapshot the event diffs against.
- `web/static/app.js` + `desktop/app/app.js` — the beacon: one window id per
  tab (`sessionStorage`, random, never a person), a word on first paint, on
  every `visibilitychange`, on `pageshow` / `pagehide`, and a restatement every
  25 s while visible.
- `mycore/service.py` — the SPEAKING half: `_maybe_away` (drain, decide, send
  through the existing `_send`), `_away_text` / `_away_keyboard` (locale packs
  under `away.*`), `_handle_away_callback` (press → console route → repaint).

## Files it keeps

| File | Written by | Holds |
|---|---|---|
| `<state>/away_presence.json` | the console only | fresh clients (`state`, `at`) and the event spool (newest first, bounded) |
| `<state>/away_out.json` | the chat service only | one row per turn: pushed or skipped, with the reason, the `message_id` it became, and each plan's decision |

Two writers, two files: neither process ever rewrites the other's file, so a
push and a decision cannot lose each other.

## The rules, and why they are the rules

- **Presence is evidence, not a guess.** A client counts for `PRESENT_TTL`
  (90 s). A hidden tab, a closed tab, a crashed browser and a machine that
  never opened the console all read as ABSENT — the honest reading of "nobody
  confirmed they are looking at this".
- **One turn, one message.** The turn id is the key and the out row is the
  dedupe: a service restart, a second poll tick or a re-drained event can
  never send the same turn twice. A re-recorded event replaces the older row.
- **Stale is not news.** An event older than `EVENT_MAX_AGE` (15 min) is
  dropped with the reason `stale` instead of arriving at the phone two hours
  late. The owner's own STOP is `stopped` (they were at the screen by
  definition), an answer with no words is `empty`, and the phone never gets
  more than `PUSH_CAP_HOUR` (6) pushes in one rolling hour.
- **No shortcut around the gate.** A press carries a plan id and an action and
  nothing else; the service turns it into the same Bearer `POST` the console's
  card makes (`/api/agent/settings-plans/<id>`, `/api/exchange/plans/<id>`).
  A press is allowed only for a message THIS service sent to THIS chat (the
  out row must exist) and only from an allowlisted user (the poll loop's
  existing gate). An untracked press is answered honestly and never reaches the
  console.
- **The phone says its own truth.** `ok` / `stale` / `unknown` / `denied` /
  `invalid` / `unreachable` are six different sentences, because "the console
  refused this key" and "the console is not running" are different problems.

## Settings

`away.enabled` (default `true`). Absent block = on: an install with a phone
should reach that phone without being taught to. An unknown key inside the
block is a refusal (400 with `unknown away key: …`), never a silent drop — a
typo must not look like a working switch.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5985/5985** ·
  `python3 tests/web_console_p3.py` → **1293/1293** ·
  `python3 tests/frontend_touch4.py` → **1374/1374** · locale packs **3370**
  keys per pack.

The lanes: core `away:` (59 legs — presence, the pure policy's reasons, the
press grammar, the offline service leg on a fake transport, and the wiring that
proves the console writes the event and the service reads it); smoke +12 (the
two HTTP faces against the live server); frontend AW1–AW12 (the page and the
window, in a real browser: hidden says away, returning says present, `pagehide`
says away, and a page without the key says nothing).

## Not in this car

- No push channel other than Telegram (the console's own notification is the
  tab in front of you).
- No away mode for cron/proactive legs — those already deliver through
  `_origin_deliver` regardless of who is watching.
- The phone cannot see the answer's tool frames, only the answer text and the
  approvals waiting; the console is still where the work is inspected.
