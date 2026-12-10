# Cron delivery target (car V-1)

A scheduled job can be created with nowhere to send its output — a message
composed in the console, or one whose chat is gone. Until this car the console
could only WARN about that ("nowhere to deliver", "last fire went nowhere
×N"): the fix lived in a config file the operator had to guess at.

Now the row that carries the warning carries the fix.

## What the operator can do

| On the row | What it sends | What it means |
|---|---|---|
| type a target, press **SET** (or Enter) | `{"action":"target","id":…,"value":"123456789"}` | pin this job to that chat |
| press **USE FALLBACK CHAT** (only when a fallback exists) | `…"value":"@fallback"` | copy the `MYCORE_WD_CHAT` slot's chat id into this job |
| press **CLEAR TARGET** (only on a job that has one) | `…"value":""` | delete the pin — the job answers to the environment again |

The status line says `target set` / `target cleared`; a refusal quotes the
server's own reason (`a target must be a chat id (digits, e.g. 123456789) or a
channel route:target`), never a generic "failed".

## One grammar, two readers

`mycore/scheduler.py` owns both halves of the question:

- `destination_of(job, fallback_ok)` — what the delivery chain WOULD do
  (car A-1).
- `parse_target(text)` — what an operator may type:

| text | becomes | why |
|---|---|---|
| `""` | `""` (clear) | an empty box is a real instruction, not a missing value |
| `@fallback` | the sentinel, resolved by the caller that owns config | the slot value never travels through the console |
| `-1001234567890` | `int` | the chain's int leg (Telegram; negative for groups) |
| `Telegram:ABC` | `"telegram:ABC"` | a channel route:target, exactly what `_origin_deliver` partitions on |
| `home`, `telegram:`, `a b:1` | `SpecError` | a bare word would be silently treated as NO target — guessing is worse than refusing |

`set_target(jobs, job_id, target)` mutates one job and returns `False` for an
unknown id (nothing is written). Clearing **deletes** the `origin` key instead
of storing `None`, so a cleared job is byte-identical to one that never had a
target.

## The route

`POST /api/cron {"action":"target","id":…,"value":…}` — Bearer, same handler as
pause/resume/run/catchup:

- `200` + the updated row (`cron_row`, the same shape `GET /api/cron` serves),
- `400` on a value the grammar refuses, on a missing value (clearing must be
  explicit), or on `@fallback` when no fallback chat is configured,
- `404` for an unknown job id (validation first, lookup second),
- `500` class-only when the registry cannot be written.

`GET /api/cron` gained `fallback_chat: bool` — whether a fallback EXISTS.
Presence only: the chat id stays in the slot, which is why the console can
offer the pin without ever reading the value.

## Honest limits

- The job fires on the SERVICE process's tick; the console only writes the
  registry. A `target` write takes effect at the next fire.
- `@fallback` COPIES the slot's current value. Change the slot afterwards and
  the job keeps the copied id — that is what "pin" means, and the row shows it
  as `origin <id>` so it is visible rather than implied.
- A pinned route still has to exist: an unknown channel route falls through the
  delivery chain exactly as it did before (car A-1's label then reads honestly).
- Deleting the chat on Telegram's side cannot be detected here; the row's
  `last_delivery: none` + `lost_count` remain the only evidence, and they stay.

## Gates

core `test_cron_target` (30 checks: the grammar both ways, the round trip, the
route's four answers, the slot never echoed) · console smoke 6 legs (the live
route wires it) · console UI 15 legs (row control, ENTER, refusal text,
explicit clear, zh copy, zero page errors).
