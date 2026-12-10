# Shared threads across bots (car AD-1, 0.5.160)

**The problem this ends:** the dog answers on the Telegram bot and on nine
channel adapters, and every one of them kept **its own transcript** — the
conversation key *is* the sender (`route:sender` on a channel, the chat id on
Telegram). Two phones therefore meant two conversations: ask on phone A, then
pick up phone B, and the dog has never heard of the first question.

> **One conversation, several devices.**

A **bridge** is a named set of members that share one transcript, with each
turn's text mirrored to the others.

```json
{"channels": {"bridges": [
  {"name": "phones", "members": ["telegram:812345678",
                                 "feishu:oc_a1b2c3"], "mirror": "turn"}]}}
```

## Where it lives

| Piece | File |
|---|---|
| the rules (pure, no IO) | `mycore/bridges.py` — `parse_member`, `member_key`, `inbound_member`, `normalize`, `bridge_of`, `shared_key`, `others`, `clip` |
| the one seam | `Service._session_path` / `_override_path` / `_archive_session` → `_bridge_stem` |
| the mirror | `Service._mirror_turn` (after the origin's own delivery) → `_mirror_one` |
| the save grammar | `web/server.py` `_validate_bridges` (same `normalize` the service reads) |
| the view | `GET /api/channels` → `bridges: {bridges, problems}`; `web/static/app.js` `renderBridges()` + `#chanBridgeCard` |

A member is `route:target`, the exact shape `channels.Inbound.key` already
uses. The route is a **closed set** (the bot plus the nine adapters); a
Telegram target must be a chat id; every other target is kept **verbatim** —
Feishu's `ou_…`/`oc_…` and Slack's `U0…` are case-sensitive, so nothing here
normalizes them.

The **target**, not the sender, decides which member a message belongs to: a
member is the address a mirror has to be *sent* to, which is also the address a
person recognizes. The sender is only the fallback for an adapter that reports
no target.

## Why the shared file is `bridge-<name>`, never `route:target`

Session files are named after their key, and member keys contain a **colon** —
illegal in a Windows file name. So a bridge never writes a member key: it
writes `bridge-<name>`, and the name grammar (`[A-Za-z0-9][A-Za-z0-9_-]{0,23}`)
is what makes that a legal stem on every OS this ships to. The prefix is also
what the session list, the archive rotation and the console all read, so one
name covers the transcript, the `/model` override and the rotation.

Because the mapping happens in `_session_path` — the single resolver every
thread-derived fact goes through — the transcript, the `/model` override, the
steering key and `/sessions` can never disagree about which conversation this
is. There is no second place to keep in sync.

## What a mirror is, and what it is not

The mirror is sent **strictly after** the origin's own message left the
machine, one message per other member, over that member's own road (the
Telegram sender for a `telegram:` member, the adapter's own `send` for a
channel route). Its text is four lines:

```
shared thread "phones" · from discord
Q: <the question, clipped>
A: <the answer, clipped>
[text clipped]        (only when a half was cut)
```

Each half is hard-capped at **1500 characters** (`CLIP_CHARS`). A phone that
receives only a truncated copy must never be able to fail the one real
delivery, so the cap is enforced on the copy, not negotiated.

- **Text only.** Files, voice notes and images stay at the origin — a mirrored
  sentence is a reading convenience, not a delivery guarantee for media.
- **Commands are not mirrored.** `/model`, `/sessions`, `/cron` belong to the
  device that pressed them; mirroring a command would run it twice.
- **Never retried, never fatal.** A send failure writes one
  `BRIDGE_SEND_FAIL` line (member id redacted to its last 4) and the turn
  continues. A mirror can cost a log line; it can never cost an answer.
- **No loop.** A member belongs to at most one bridge, and the origin is
  excluded from its own mirror targets, so a mirror can never bounce back or
  fan out through two hops.

## The closed grammar (fail-closed, report-only)

`normalize()` drops what it cannot honour and reports **why**, with a kind
word — the console prints the kind and the name/member, never an invented
sentence (the rule car AA-1 set for topology classes).

| kind | means |
|---|---|
| `bad_bridge` | the entry is not an object |
| `bad_name` | the name is not `[A-Za-z0-9][A-Za-z0-9_-]{0,23}` — it must be a file stem |
| `dup_name` | two definitions claim the same name (first valid one wins) |
| `bad_mirror` | `mirror` is neither `"turn"` nor `"off"` |
| `unknown_key` | the entry has a key other than `name`/`members`/`mirror` |
| `bad_members` | `members` is not a list of 2–6 entries |
| `bad_member` | an entry is not `route:target` with a known route |
| `dup_member` | the same member appears twice in one bridge |
| `one_bridge` | the member already belongs to another bridge |
| `too_many` | more than 8 definitions in one block |

Absence is not an error: no `channels.bridges` block, or an empty list, means
"every bot keeps its own conversation" and the console says exactly that.

## The console card

`#chanBridgeCard` (inside Channels, Advanced tier) draws one row per **stored**
definition — including a definition the server refuses, so the leftover a hand
edit created is visible and one `REMOVE` away from being repaired. The
refusal list is printed from the server's own `problems`, never re-derived.

Two payload rules, both load-bearing:

- **The whole list is written back on a card edit** (`deep_merge` replaces a
  list wholesale, and removing the last thread has to persist).
- **An unrelated channel edit ships no `bridges` key at all.** `GET
  /api/settings` shows the stored document, so writing the block back on every
  channel save would silently delete exactly the hand-edited leftovers the
  problems line is reporting.

## Honest limits

- **One transcript means one context window.** Two phones sharing a
  conversation also share its growth: the compaction cap applies to the bridge
  as a whole, not per device.
- **Members still need their own allowlist.** A bridge says "these talk to each
  other", not "anyone may talk to me": `channels.<route>.allow` and the
  Telegram allowlist still decide who gets an answer at all.
- **Deleting a bridge does not merge the old transcripts.** Two threads that
  already existed keep their own files; the shared file starts empty and the
  old ones stay readable in `/sessions`.
- **The console lists the shared thread as one conversation.** That is the
  point, and also a limit: the `/sessions` list no longer tells you which
  device asked what — the mirror text does ("from discord").
- **Mirrors are copies, not receipts.** `BRIDGE_MIRROR` says a copy left this
  machine, not that a person read it.
- **A bridge is not a group chat.** Every member still talks to the dog in its
  own private thread; members never see each other's ids.

## Gates

- core **+56** (`test_bridges`, `test_bridges_settings`): the member grammar
  (closed route set, Telegram id shape, verbatim case-preserved ids, the forum
  topic and console ids rejected), `inbound_member` target-first with the
  sender fallback, `normalize` shape and **every** refusal kind, `shared_key`
  colon-free and a legal stem, `others` order and origin exclusion, the
  three container shapes, `clip`'s hard cap, and every kind refused at the SAVE
  seam with an actionable sentence (plus `bridges` no longer drawing "unknown
  channels key", and the shipped default document still validating).
- core service legs: both members resolve to one transcript, the turn lands in
  the shared jsonl and never under a member key, the origin is answered first
  and the mirror second, the mirror names the bridge/route/question/answer,
  `BRIDGE_MIRROR` names bridge and route and no member id, the `/model`
  override and the archive rotation share the stem, the cache is reused and
  invalidated by a settings change, a command is never mirrored, `mirror=off`
  answers the origin only, an unreachable member costs one line and nothing
  else (and its adapter is never asked), a long turn is mirrored clipped and
  says so, a **mixed** bridge sends the origin over the TG road and the mirror
  over the channel road, two Telegram chats mirror through `_send`, and with
  no bridge the session key, the path and the absence of any `BRIDGE` line are
  byte-identical to the old product.
- console smoke **+4**: `/api/channels` always carries the shape (never
  absent, never `null`), a legal bridge round-trips with the default mirror
  mode, an unknown route is refused at save time while the stored block is
  unchanged, and an empty list removes the block and persists.
- console UI **+22**: a row per stored thread with its file stem and raw
  members, the mirror state announced (`aria-pressed`) and named per thread,
  the server's refusals printed verbatim (kinds, names, members, no stray
  braces), the add form, a press flipping the announcement, the whole list
  written back with the flipped mirror, a refused leftover written back as it
  stands, delete repairing it and shipping the shortened list, add taking
  `route:target` members with the default mirror, an unrelated channel edit
  shipping **no** `bridges` key, an empty list saying what it means, a server
  with no field rendering no card, the zh labels (title, mirror words, the
  button names carrying the thread name, no raw key, no stray placeholder),
  a 390px phone with no horizontal scroll, and zero page errors.
