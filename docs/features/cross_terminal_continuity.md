# Cross-terminal pick-up — start at the desk, finish on the phone

Status: shipped in car B-4, 2026-12-09. Design authority:
[../design/cross_terminal_continuity_design.md](../design/cross_terminal_continuity_design.md).

Every terminal keeps its own transcript: `web.jsonl` for the console, one
`<chat_id>.jsonl` per Telegram chat, one `<route>:<sender>.jsonl` per channel
route. That is deliberate (two writers over one file were never safe, and a
channel room may hold somebody else's words). What was missing is the
**bridge** — the owner starts something at the desk and wants to finish it on
the phone.

## One command, one card

| Surface | How | What happens |
|---|---|---|
| Telegram | `/pick` | lists up to three recent conversations from other terminals, one button each |
| Telegram | `/pick <n>` or a button | copies that conversation's latest turns into THIS chat |
| Console | Chat → **Sessions** card | every row now names its terminal and turn count; a foreign row shows **CONTINUE HERE** (a copy), the console's own rows keep **OPEN** (X20's move) |
| Console | `POST /api/chat {action:'continue', id}` | the same copy, server-side |

The dog answers with a receipt that is also the last transcript row:

> Picked up 12 turns from the console (2 hours ago). The original stays
> there.
> Where it stopped: "…where we were: the release checklist"

## The rules (all in `mycore/continuity.py`)

- **A copy, never a move.** The source file is opened for reading only and
  stays byte-identical. Opening a Telegram row in the console used to take
  the thread away from Telegram; that action now answers 400 and names
  `continue` instead.
- **What crosses:** `user` and `assistant` text only — the last 10 rows
  trimmed to start on a `user` row, 2,000 chars per row, 8,000 chars per
  copy, a truncated row marked ` …[truncated]`, original timestamps kept.
- **What never crosses:** tool calls and their results, the system stack,
  attachments and image bytes, credentials, settings, and every message the
  owner has *forgotten* (the D31 read-time filter runs on the source, and an
  unreadable forget ledger refuses the copy instead of guessing).
- **Owner surfaces only.** Destinations are the console and a **private**
  Telegram chat; a group, supergroup or forum topic is refused with one
  honest line and zero writes (the copied tail may hold things told to the
  dog in private). Sources are the console and Telegram chats — a channel
  route is never offered, because its sender may not be the owner.
- **One rule, one place.** `session.terminal_of` classifies a session id;
  the session list and the bridge both call it. Wording lives in the locale
  packs (`pick.*`, `sess.terminal.*`), facts live in the module.

## Bounded and honest

| Situation | Answer |
|---|---|
| Bad id | 400, id never echoed |
| Unknown id | 404 |
| Source is this very conversation | 200 `{bridged:false, reason:"same"}` |
| Nothing survivable (empty, or all forgotten) | 200 `{bridged:false, reason:"nothing_to_carry"}`, nothing written |
| Source or ledger unreadable | 503 / `pick.unavailable`, nothing written |
| A turn is running in this chat | 409 "wait for the current turn" |
| A `/pick` button from an older list | answered as stale, nothing written |

`/pick` is answered but **not published** in `setMyCommands` — it is a
sub-action of `/sessions` (the same rule `/rewind` and `/peer` follow), so
the bot menu stays byte-identical.

## Honest limits

- A copied row is an ordinary transcript row. After the bridge the model
  cannot tell it from something said in this chat — the **receipt row is the
  only marker**, and it is a message, not metadata.
- The bridge carries **text**, so an answer that was mostly tool work
  arrives as its final text only.
- `turns` in the session list is counted inside the scan window (1 MiB per
  file); an older giant session reports a lower bound and the row says
  `partial`.
- Two profiles are two dogs: their state directories differ, so nothing
  bridges between them (by design).
- Nothing here talks to a network: no relay, no directory, no server of
  ours in the middle.

## Standing gates

- `python3 -m mycore.tests.run` → **4953/4953** (the `continuity` lane: the
  terminal rule for every id shape; the list columns; the tail/per-row/total
  caps and the user-row start; `same` / `not_found` / `bad_id` / channel
  refusals; `apply()` writing rows plus the receipt while the source stays
  byte-identical; a forgotten message never crossing; the age buckets; and
  the Telegram `/pick` list, receipt, `pk:` button, stale rule and
  group-chat refusal with zero writes)
- `python3 tests/web_console_p3.py` → **1012/1012** (car B-4 legs: the
  session list names the terminal and the turn count, `continue` without a
  Bearer is 401, an empty source writes nothing, unknown/bad ids are
  404/400, `resume` on a foreign id is 400 naming `continue` and leaves the
  source byte-identical, the copy lands in the console transcript, and the
  source survives)
- `python3 tests/frontend_touch4.py` → **471/471** (B4-1…B4-12: the card
  names each row's terminal and turns, OPEN only for console rows,
  CONTINUE HERE posts `{action:'continue', id}` and the transcript is
  reloaded from the server, the zh pack follows, zero page errors)
- locale packs **2551** keys each (`python3 lib/i18n.py --validate`);
  `python3 tests/source_lang_check.py` → 0 CJK in source
- Standing numbers: core **4702** · smoke **969** · frontend **510** ·
  packs **2551** · modules **80** · capability docs **65** · LOC **51.3k**.
