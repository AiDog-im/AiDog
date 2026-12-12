# Proactive budget — how often the dog may speak unprompted

Status: shipped in the cars A-3, P-B and P-C (2026-12-08). Design authority:
[../design/proactive_service_design.md](../design/proactive_service_design.md).

**The product already speaks first in six places.** This feature adds the one
thing that makes proactive service bearable: a single budget and quiet window
for the messages the product sends **because it noticed something**, plus a
decay rule that quiets the dog when the owner stops answering.

## Two classes of outbound message

| Class | Lanes | Budgeted |
|---|---|---|
| **Observation** — the product noticed something | SENSE findings, owner-profile push, outer-search rows, the daily check-in | **yes** |
| **Commissioned** — the owner asked for it | cron jobs, mission reports, pipeline drafts, the staged release notice, the deploy watchdog | **never** |

A "do not annoy me" cap must never eat a reminder the owner scheduled, so
only the observation class passes through the gate. In practice that is **one
seam**: lanes 1–3 already share `sniff.delivery_take`, called from
`service._maybe_sniff`.

## The gate (in order)

1. **Global quiet window** — `mycore.proactive.quiet_hours`. A lane keeps its
   own window where it already lives (`sniff.quiet_hours`,
   `mission.quiet_hours`); the two windows union, without a second parser.
   A malformed window is **off**, so a typo can never silence the product.
2. **Rate** — `min_interval_s` since the last confirmed send (`0` = off; the
   daily cap is the real guard).
3. **Daily cap** — `daily_cap` messages per **Beijing** day.
4. **Decay** — three consecutive unacknowledged proactive messages halve the
   cap; six remove it for the day. The owner's next inbound message (any
   channel) acknowledges and resets the streak.

A held batch is **not** marked delivered: the gate runs *before*
`delivery_take`, which owns the mark-first write, so the next window retries
the same batch instead of losing it.

## Settings — `mycore.proactive`

```jsonc
{"enabled": false,        // the lanes this car ADDS (daily check-in) — never
                          // the lanes that already ship
 "quiet_hours": "",       // "" = per-lane windows only (today's behaviour)
 "daily_cap": 12,         // 1..96, live whether or not `enabled` is true
 "min_interval_s": 0,     // 0..86400, 0 = off
 "mode": "digest",        // digest | chatty
 "checkin_at": "",        // "" or HH:MM
 "tags": [], "mute_tags": [],
 "channel": "tg"}
```

The constraint ships **on** and the feature ships **off**: a fresh install
bounds unprompted speech without ever starting a conversation on its own.

## Honest failure modes

- A malformed block degrades to these defaults and logs one
  `PROACTIVE_ERR phase=config` line — a typo never silences the dog.
- A missing, corrupt or oversized state file
  (`<state>/proactive/budget.json`) reads as a fresh state.
- A write failure leaves the message **uncounted** rather than crashing a leg
  (`PROACTIVE_ERR phase=spend`).
- Log-only delivery (no chat target configured) spends no slot.

## Interest tags — MUTE / MORE (the Telegram face)

Two owner controls shape *which* interest tags may speak. `MUTE <tag>` puts
the slug in `mycore.proactive.mute_tags` **and** takes it out of `tags`;
`MORE <tag>` does the reverse. The two lists are therefore never both holding
the same tag, and the rule lives in exactly one place
(`mycore.proactive.tag_action`) — the console `POST /api/proactive` and the
Telegram button both call it, so they cannot disagree.

**One rule, two call sites.** A muted tag is filtered where it would
otherwise act:

| Call site | Stops |
|---|---|
| `propush.wants_push` (via `propush.muted_slugs`) | a **new** finding for a muted tag ever being raised |
| `sniff.delivery_take(muted=…)` | an **already raised** row for a muted tag ever being spoken |

The delivery filter runs *before* `mark_delivered`, so a muted row keeps
`delivered=false`: un-muting it lets the very same row speak. **Mute is not
delete** — nothing is lost while it is on.

**In Telegram**, a pushed SENSE observation carries an inline keyboard: one
row per interest tag (`MUTE <slug>` | `MORE <slug>`), at most four tags,
labelled from the locale packs. The pressed callback is untrusted input: it
passes the ordinary allowlist gate, the slug is re-validated by the tag
grammar, and only then does the rule run. On success the bot appends
`<action> <slug> ✓` to the tapped message and **detaches the keyboard**; on
refusal it answers an honest toast and writes nothing. Only the slug is ever
logged (`PROACTIVE_MUTE tag=…` / `PROACTIVE_MORE tag=…`), never the finding it
belonged to. A batch with no tag carries no keyboard at all, so a plain push
stays byte-identical.

## The daily check-in — the one lane that spends tokens

`enabled=true` **and** `mode=chatty` **and** a `checkin_at` time turn on ONE
bounded message a day (`service._maybe_checkin` → `mycore.checkin`). It is
opt-in for a reason: it is the only proactive lane that costs model tokens.

- **Sources, in priority order**: the interests the owner allowed (`tags`
  minus `mute_tags`) → today's still-undelivered observations → the newest
  session's tail (a bounded excerpt). Nothing is taken or marked: the SENSE
  lane still owns delivery.
- **Bounds**: ≤1 model turn per Beijing day (`checkin_day` in the state
  file) · tools off (`tools=[]`) · small `max_tokens` · **≤300 characters**
  (hard cut, no rewrite) · never inside the quiet window · never while a turn
  is live · never within 24 h of any proactive message · still under
  `daily_cap`.
- **The NOTHING contract**: the prompt says *"If there is nothing worth
  saying, answer with exactly this word and nothing else: NOTHING"*. A
  NOTHING reply (any case, any trailing punctuation, full-width spelling, or
  empty) sends nothing and spends nothing — `PROACTIVE_SKIP
  lane=checkin reason=nothing` — so the dog never invents work to look busy.
- **The prompt leaves nothing behind**: credential shapes are masked, paths
  and chat-id-shaped digit runs are replaced, and every source is bounded
  before the request leaves the machine. Honest limit: the masker is
  shape-based, so an arbitrary passphrase has no shape to match.
- **Delivery** goes through the one chain (`_origin_deliver`), with the tag
  keyboard left off (a check-in carries no finding behind it) and the outbound
  path scrubbed exactly like a SENSE batch. A log-only delivery (no chat
  target) takes no budget slot but still marks the day, so a misconfigured
  install cannot burn a model turn every minute.

## Observability

One line per decision, never content, never a credential:

```
PROACTIVE_SAY   lane=sniff n=2 sent=3/12 delivered=wd
PROACTIVE_HOLD  lane=sniff reason=quiet sent=3/12
PROACTIVE_HOLD  lane=sniff reason=cap sent=12/12
PROACTIVE_ACK   lane=observation streak=0
PROACTIVE_ERR   phase=config err=mycore.proactive.daily_cap must be ...
PROACTIVE_HOLD  lane=checkin reason=early          (once per reason CHANGE)
PROACTIVE_RUN   lane=checkin                       (the hold cleared)
PROACTIVE_SKIP  lane=checkin reason=nothing
PROACTIVE_SAY   lane=checkin chars=142 sent=4/12 delivered=wd
PROACTIVE_ERR   lane=checkin err=ModelError
```

## Gates

- `python3 -m mycore.tests.run` — the `proactive:` lane (grammar first-error
  and value non-echo, the Beijing day key, the cap/interval/decay gates, the
  malformed-window-off rule, atomic bounded state I/O, ack-by-inbound, and
  the two absences: no model client, no transport, no send seam).
- `python3 tests/web_console_p3.py` — the `mycore.proactive` settings
  partition (documented defaults, a valid round trip, seven 400s) and the
  `POST /api/proactive` tag legs (both lists move, no tag in both, a repeat
  never duplicates or reorders, five shape-only refusals writing nothing).
- The `checkin:` lane covers `mycore.checkin` (every `due()` reason, the
  Beijing point and day cut, the 24 h gap, the quiet union, in-flight, the
  NOTHING contract, the 300-character cut, the prompt's sources and its
  zero-credential / zero-path / zero-id discipline, the two AST absences) and
  the ONE service leg (off = zero model calls, due = one turn and one send,
  NOTHING = nothing sent and nothing spent, a model failure = one log line
  after which the leg still speaks, a live turn holds it).

- **Standing gates**: `python3 -m mycore.tests.run` → **5099/5099** ·
  `python3 tests/web_console_p3.py` → **1064/1064** ·
  `python3 tests/frontend_touch4.py` → **471/471** ·
  locale packs **2887** · `python3 tests/source_lang_check.py` → 0 CJK ·
  `python3 deploy/check_publish.py` → READY (0).
