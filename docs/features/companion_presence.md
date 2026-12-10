# Companion presence and the novice door (car A-6)

Design authority: `docs/design/novice_pet_experience_design.md`.

Two products in one car, because they answer the same user: a first-time
owner of an AI dog.

1. **A body.** `GET /api/companion` serves ONE derived state — `thinking`,
   `watching`, `waiting`, `asleep`, `awake` — and the console renders it as
   a chip in the persistent top bar. The state is computed by
   `mycore.presence.derive()` (pure: no file, no clock, no network) from
   facts the kernel already holds: a console or service turn in flight, a
   running mission, armed watch targets, enabled cron jobs, whether a brain
   is configured, and the age of the newest session file. Nothing is
   simulated: there is no mood, no animation of feelings, no timer that
   advances the dog.
2. **Doors.** The 2026-12-08 stress run found D-11: with no access token the
   CHAT card accepted text and SEND did nothing but print a small line. Now
   the console paints a **door** — a persistent, dismissible transcript row
   with the ONE button that repairs the refusal — on load (before any
   failed send), on a refused send, and in the IMAGE / VOICE status lines.
   The button opens Settings, reveals the Access card (Guided settings hide
   cards), scrolls to and focuses `#tokenInput`, whose own `onb.accessHint`
   already explains where `WEB_TOKEN` lives and that a whole
   `export WEB_TOKEN=…` line may be pasted.

## Contract

- **Presence only.** `/api/companion` is loopback, no auth, the same trust
  class as `/api/status`. Its payload is counters, booleans and one age; the
  module cannot emit a path, URL, chat id, message or credential because it
  is handed nothing else.
- **Unknown never becomes a claim.** A missing fact normalises to its
  neutral (0 / False / None), and an unknown `brain` reads as "not ready
  yet" rather than as capability we could not confirm.
- **One brain rule.** `web/server.py::brain_facts()` is the only place that
  decides whether a model is configured (a filled `MODEL_API_KEY`, a
  non-default endpoint, or a 200 from the shipped keyless loopback
  gateway). `GET /api/journey` stage L1 and the companion's `brain` fact
  both read it, so the journey card and the chip can never disagree. The
  probe result is cached for 60 s — a status surface must not dial the
  model on every poll.
- **Watching outranks waiting.** A keyless install really does watch pages
  and run reminders, so "I cannot talk yet, but I am already working" is
  the honest answer; the state machine says so.
- **No model call, no telemetry.** The strip is local counters only.

## Facts → state

| state | reason | fired by |
|---|---|---|
| `thinking` | `turn` | a console turn (`_active_turns`) or a service turn (`TURN_START` without a matching end) |
| `watching` | `mission` / `watch` / `jobs` | a running mission, enabled SENSE sources, unpaused cron jobs (in that order) |
| `waiting` | `brain` | no brain configured (conservative for unknown) and nothing armed |
| `asleep` | `never-spoke` | a brain exists but no session file has ever been written |
| `awake` | `idle` | everything else |

## Consoles surfaces

- `#petChip` (top bar, every view). States map to the audited status-pill
  family; the live state breathes on its dot only (ink keeps full contrast;
  `prefers-reduced-motion` stops it). Click = the action that state
  supports: `waiting` opens the token/brain card, everything else opens
  Chat (or the SENSE board for `watching`).
- `#chatBadge` now speaks the companion's word for a live turn ("working")
  instead of the protocol word ("streaming").
- The door row: `.chat-row.door` + `.chat-bubble.chat-door` with
  `.chat-door-text`, one `.chat-door-go` button, one `.chat-door-x`
  dismiss. Dismissing restores the plain empty state; the next blocked
  attempt paints it again.

## Standing gates

- `python3 -m mycore.tests.run` → **4953/4953** (the `presence:` lane, 35
  legs: the closed state/reason/fact sets, totality over non-dict inputs,
  the normaliser refusing a bool as a count and a NaN/negative age, every
  state reachable, every precedence rule, unknown `brain` never claiming
  capability, purity — no mutation, deterministic, and a secret-looking
  extra fact never copied through)
- `python3 tests/web_console_p3.py` → **1012/1012** (the console legs:
  `GET /api/companion` answers loopback without a token with exactly the
  documented facts and types, carries no path/URL/credential, agrees with
  `GET /api/journey` on the ONE brain rule, reports a live console turn as
  `thinking`, and still answers one honest state when the mission registry,
  the SENSE grammar and the brain probe all fail at once)
- `python3 tests/frontend_touch4.py` → **471/471** (chip legs: all five
  states in both packs wear the pack's own words and clear WCAG AA with
  zero page errors, the chip hides itself when the read is unavailable, and
  the `waiting` chip lands on a focused `#tokenInput`; door legs TD1–TD11:
  a token-less console paints the door before any send, its copy is packed
  (never a raw key) and AA, GO lands on a VISIBLE focused `#tokenInput` in
  Settings, dismiss restores the empty state, a 401 re-opens the door, and
  a tokened console never shows one)
- locale packs **2551** keys each (`python3 lib/i18n.py --validate`);
  `python3 tests/source_lang_check.py` → 0 CJK in source
- Standing numbers: core **4702** · smoke **969** · frontend **510** ·
  packs **2551** · modules **80** · capability docs **65** · LOC **51.3k**.
