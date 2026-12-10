# Per-chat spend caps — a daily budget for EACH conversation

Status: shipped in car B-3, 2026-12-08. Design authority:
[../design/chat_budget_design.md](../design/chat_budget_design.md).

The 2026-11-27 pre-audit (§5.5) recorded the gap this car closes: the meter's
rows carried `{ts, day, ep, model, ok, in, out, cached, err}` — **no chat
attribution at all**, so per-chat spend was not merely unenforced, it was
*unknown*. `budget_chars` is a compaction threshold, and `guardrails`'s
`usd_day` / `token_day` cap the WHOLE install. This car adds the missing
unit: one conversation.

## Two halves, one file

| Half | Where | What it holds |
|---|---|---|
| Attribution | `mycore/chatbudget.py` | `<state>/chatbudget.json`: `{day, chats: {"<16 hex>": {in, out, calls}}}` |
| The cap | `mycore/leash.py` (`chat_gate`) | settings `mycore.leash.chat_caps` |

**What "chat" means** — the unit a person experiences as a conversation:

| leg | key |
|---|---|
| Telegram / channel service | `tg:<chat_id>` |
| console (chat, `/v1`, webhook) | `console` |
| scheduled job | `cron:<job id>` |
| mission / subagent / proactive check-in | `bg` |

Family groups (`tg:<id>/<thread>`) collapse onto the chat id: the cap is per
person, not per topic.

**Zero echo.** Keys are hashed — `sha256(key)[:16]` — so the file can never
leak a chat id, a group name or a topic title. The CONTROL table labels a row
only when the console *already* shows that object (the session list, the
scheduler, the two shared buckets); an unmapped hash renders as
`chat <8 hex>`, never a fabricated id.

**One accounting point.** `record()` is called from
`mycore.model.ChatClient._record_usage` (success) and beside the error
branch's `meter.record` — the same attempts the meter sees, so attribution can
never drift from usage. The client learns its key at construction
(`ChatClient(cfg, chat_key=…)`); the request payload is built from an explicit
key list, so `chat_key` can never reach the wire (pinned by a test).

**Bounded.** UTC days (the same clock the global guardrails use — one clock,
not two), at most 64 chats (least-recently-used dropped, one
`CHATBUDGET_DROP reason=lru` line), atomic write, and a file over 256 KiB is
reset rather than read (`CHATBUDGET_RESET`). An absent/unreadable store
answers `available: false` — never a fabricated `0` that reads as "spent
nothing".

## The cap

```json
"mycore": {"leash": {"chat_caps": {
  "enabled": false, "tokens_day": 0, "usd_day": 0.0, "exempt": []
}}}
```

Shipped **off** (`enabled: false`, both caps 0): a fresh install behaves
today. `tokens_day` is an int ≥ 0, `usd_day` a float ≥ 0 priced through the
EXISTING `usage.model_pricing` (the table's `default` row — per-chat rows carry
the in/out split, not a model) and `leash.usd_rate` — no second pricing table.
`exempt` is at most 8 keys from the closed set (`console`, `bg`, `tg:<id>`,
`cron:<id>`); a rejection names the field, never the value.

`leash.chat_gate(settings, chat_key)` → `(ok, code, ctx)`, code
`"budget_chat"`, ctx `{used, limit, unit, hashed, day}` — the hash, never the
id, so a log line can point at the console row without printing who it is.
Checked at the four legs where `leash.gate` already runs: the Telegram
pipeline, the console (chat, `/v1`, webhook — 429 with the localized line), the
cron prompt turns (a held job stays due — never a consumed window), and the
mission tick (background legs share the ONE `bg` bucket). **Unknown counts
never block** ("unknown never blocks" is the repo doctrine) and the row renders
`UNKNOWN` instead of dressing up as OK.

## What a cap can and cannot do

- Checked **before** a turn starts and counted **after** every model call: a
  turn that starts under the cap may finish over it by that one turn's own
  spend; the NEXT turn is refused. The honest bound is "one turn", not "one
  token". Mid-stream cancellation is a different car with a different risk
  profile (it can truncate a paid call mid-flight).
- A tool-less, model-less leg (sniff sweep, evolution mark, the zero-token
  lane) spends nothing and is never blocked.
- The counter is **per profile**, not per process: `chatbudget.json` lives in
  the profile's state dir and every process on that profile (the chat
  service, the web console, a desktop HUD running the same profile) adds to
  the same file, so their spend IS counted. What is outside it: a **second
  profile** (its own file) and a **lost concurrent update** — an atomic
  replace prevents a torn read, and two writers racing can only under-count,
  never invent spend. It counts what the provider REPORTED: a provider that
  omits usage gives no count (the call is still counted; the tokens are not
  guessed).

## Surfaces

- **CONTROL card** (the existing Guardrails card): the enable switch, two
  inputs, the exempt list, and a read-only table of today's per-chat rows
  (`tg 3430 · 12,000 tokens · 8 calls · $0.42 · OVER`) labelled by the
  console's own names. Nothing in it is sent anywhere.
- **`GET /api/control`** gains `chat_caps` (limits + the rows). **`POST`**
  stays the one settings write path and always writes the WHOLE `mycore.leash`
  block, so a sibling field can never be emptied by a partial save.
- **Telegram** answers a held turn with one localized line (never silence);
  `/budget` (typed, never in the menu — `setMyCommands` stays byte-identical)
  answers the install guardrails plus THIS chat's row when a cap is set.

## Standing gates

- `python3 -m mycore.tests.run` → **4981/4981** (the `chatbudget` lane: key
  hashing is 16 hex and the file never carries the id, the record/used
  roundtrip, absent counts never fabricated, bad keys and bad numbers refused
  without a write, day rollover, the 64-chat LRU with its one drop line and
  MRU re-insertion, corrupt/oversized reset (self-healing, one log line, no
  tmp file), `rows()` busiest first, the cap grammar's thirteen refusals with
  the zero-value-echo rule, `enabled: false` touching no file, under/over with
  real ctx, the exempt key, the USD cap through the shared FX cache, an
  unpriced install reporting UNKNOWN without blocking, `chat_status` rows and
  states, the no-payload-leak assertion on `ChatClient`, and the `/budget`
  read face — answered rather than unknown, the honest "cap off" line, this
  chat's row with its state, and one read-only reply that writes nothing)
- `python3 tests/web_console_p3.py` → **1019/1019** (the console legs:
  `chat_caps` ships OFF with an empty table, seven grammar refusals name
  `chat_caps`, a valid write round-trips, a turn under the cap is counted and
  labelled `console` with no id on disk, a 1-token cap refuses the next turn
  with 429 + `budget_chat` + honest params, the table marks the over row, an
  exempt console still answers, and the block restores to OFF)
- `python3 tests/frontend_touch4.py` → **471/471** (CB1–CB10: the fields live
  inside the existing Guardrails card, prefill from the stored block, the
  table's labels/tokens/calls and its OVER mark, UNKNOWN — never `0 tokens` —
  for an unreadable read, a save that writes the whole `chat_caps` block, the
  zh repaint keeping the numbers exact, and the over-cap banner on the chat
  surface in both packs with zero page errors)
- locale packs **2563** keys each (`python3 lib/i18n.py --validate`);
  `python3 tests/source_lang_check.py` → 0 CJK in source
- Standing numbers: core **4702** · smoke **969** · frontend **510** ·
  packs **2563** · modules **80** · capability docs **65** · LOC **51.5k**.
