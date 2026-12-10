# Channel delivery evidence (car X-1, 0.5.152)

**The problem this ends:** nine route rows could read `enabled · configured`
forever without a single message having ever left the machine. `configured` is
a setting — it says the slots are filled and the shape is plausible. It says
nothing about whether the provider accepted anything, and the console was
happy to imply the rest.

Inbound health already existed (`<route>.health`: *can we still hear?*). This
car adds the other half (`<route>.out`: ***were we ever heard?***).

## Where it lives

| Piece | File |
|---|---|
| the record | `<state>/channels/<route>.out` (JSON, atomic temp + `os.replace`) |
| the writer | `Channel._record_out()` — the ONE place `send` / `send_message` / `send_file` all funnel through |
| the early-refusal seam | `Channel.record_refusal()` — for the console's 409s, which answer before `send()` is reached |
| the view | `Channel.outbound_health()` → `outbound_health_map()` → `GET /api/channels` row field |
| the sentence | `web/static/app.js` `paintOutboundNotes()` + `#chanList [data-chan-outbound]` |

```json
{"last_ok_ts": 1796881800.6, "last_fail_ts": 1796881860.2,
 "ok_count": 3, "fail_count": 2, "consec_fails": 2,
 "last_reason": "failed"}
```

Timestamps, four counters and **one class word**. No credential, no message
body, no sender, no provider text — enforced by construction, because
`last_reason` is coerced into a closed set:

| class | means |
|---|---|
| `ok` | the adapter accepted the send |
| `disabled` | the route is off in settings |
| `unconfigured` | a slot/setting is missing (the class only — never the slot name) |
| `refused` | refused before sending (empty text/target, a subject a route cannot carry, a missing file) |
| `failed` | the adapter rejected or raised |

An unknown class from any caller is stored as `failed` — a caller cannot
smuggle a string into the file, and the test proves it with `record_refusal("nonsense-class")`.

## What the row says

| record | the row |
|---|---|
| nothing on file | `outbound: never attempted` (grey) |
| `ok_count > 0`, `consec_fails == 0` | `outbound: delivered · 5m ago · 3 total` (green) |
| `ok_count > 0`, `consec_fails > 0` | `outbound: 2 failed since the last delivery (5m ago)` (red — keeps both facts) |
| `ok_count == 0`, `ever` | `outbound: never delivered · last attempt 12s ago (not configured)` (red) |
| filed unreadable / absent | **nothing at all** (shape-hide) |

The fourth row is the point of the car: a route that has been tried and never
worked is *not* the same as a route nobody touched, and neither is a route
that worked yesterday.

## Decisions

- **Record inside the adapter, not at each call site.** Three outbound paths
  (`send`, `send_message`, `send_file`) share one recorder, so a future caller
  cannot forget to stamp. The console's 409s are the one exception and get the
  public `record_refusal()` seam — the user *did* try, so "never attempted"
  immediately after a click would be the quiet lie this car exists to end.
- **A refusal is an attempt.** `disabled` / `unconfigured` / `refused` all
  count in `fail_count` and `consec_fails`. Counting only transport errors
  would let a permanently misconfigured route look idle.
- **The last good delivery is never overwritten by a failure.** `last_ok_ts`
  survives every failure, which is what lets the console say "2 failed *since*
  the last delivery".
- **Class words only, translated in the pack.** `chan.rec.failed` etc. exist
  in en+zh; an unknown class prints itself rather than borrowing a
  neighbouring word.
- **Shape-hide over a guess.** A failed read omits the field; the console then
  shows nothing. An absent field must never render as "never attempted" — that
  is a claim, and we do not have it.

## Honest limits

- **This is not a health check.** It records what happened when something
  tried; it never polls the provider on its own. A route with no traffic shows
  its last real attempt, which may be days old — the age is in the sentence
  (not a "healthy" badge) on purpose.
- **`ok` means the adapter accepted.** Some providers return 200 with an error
  body; the adapters already fail closed on those (each route's own tests),
  but this record inherits their judgement, it does not improve it.
- **One file per route, last-write-wins.** Two processes sending to the same
  route in the same millisecond can lose a counter increment. The timestamps
  stay correct; the counts are advisory.
- **The console's own test button is not a delivery guarantee.** A 200 means
  the provider took the message, not that a human read it.

## Gates

- core `test_channels_outbound_record()` — **23 legs**: never-attempted
  shape, accepted delivery, failure that preserves `last_ok_ts`, recovery
  resetting `consec_fails` while keeping `fail_count`, disabled /
  unconfigured / empty-text refusals recorded without touching the transport,
  an unsmuggable class, closed vocabulary, no credential or body in the file,
  no temp file left behind, corrupt JSON as honest unknown **and** recoverable
  by the next write, a write failure costing one `CHANNEL_OUT_FAIL` line
  without breaking the send contract, the map covering every route with the
  same shape, and `send_message` / `send_file` sharing the recorder.
- smoke — **4 legs** on the real HTTP surface: every row carries the shape, a
  409 refusal is recorded, the class word is from the closed set, and the
  post-enable attempt lands with no slot name and no message text.
- console UI — **9 legs**: delivered / broke-after-delivering /
  never-delivered / never-attempted / unknown class / shape-hide, plus zh
  translation, placeholder substitution and the translated reason word.
