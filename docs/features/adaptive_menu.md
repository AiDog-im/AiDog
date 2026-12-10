# Adaptive menu — the seventeen commands, and the two pages behind them

Status: shipped in cars N-A (menu + pages), N-B (usage counter + HABITS
card), N-C (derived shortcuts + FREQUENT page) + N-D (`/voice`), 2026-12-08.
Design authority:
[../design/adaptive_menu_design.md](../design/adaptive_menu_design.md) §2.2,
§2.3, §2.7, §4 and
[../design/voice_cast_design.md](../design/voice_cast_design.md) §4.

A beginner never has to learn a command to use the dog — but a beginner **is**
shown one menu, and until now that menu was the list of everything the dog can
do. Car N-A reorders it around the four things a new owner actually asks for
first (talk to it, watch it work, change how it sounds, change the model), and
moves everything else behind one **More** page. Car N-D adds the `voice`
entry: one command, one page, one settings block.

## The published list (Telegram `setMyCommands`)

| # | name | what it is |
|---|---|---|
| 1 | `/start` | the beginner welcome (no commands needed) |
| 2 | `/help` | the same list, grouped, in plain language |
| 3 | `/status` | session turns, current model, uptime |
| 4 | `/image` | **one ordinary turn** with a fixed prefix, using `generate_image` |
| 5 | `/research` | starts a mission (`mission.start`) on the goal that follows |
| 6 | `/memory` | what is remembered, `/memory <query>` searches, `/memory learn\|forget` writes |
| 7 | `/sessions` | recent conversations, `/sessions reset\|rewind` acts |
| 8 | `/cron` | natural-language reminders |
| 9 | `/voice` | who it sounds like — see below |
| 10 | `/model` | per-chat model |
| 11 | `/lang` | reply language |
| 12 | `/sniff` | the watching lanes |
| 13 | `/fleet` | the helper agents |
| 14 | `/checkpoint` | file checkpoints |
| 15 | `/reflect` | the reflect skeleton (facts only) |
| 16 | `/evolution` | the self-evolution loop |
| 17 | `/version` | installed vs latest |

`<= 20` names and `<= 32` characters each are Telegram's caps; both are
asserted in the `bot_menu` lane, together with the exact order above, so a
release cannot quietly reorder the menu.

**Five entries are second doors, not new gates.** `image`, `research`,
`memory`, `sessions` and `voice` each reach a capability that already existed
(a chat turn, a mission, `/learn` + `/forget`, `/reset` + `/rewind`, the
conversation block). None of them adds a permission, a settings key or a
bypass: `image` **is** one chat turn (so it spends like one, and the model
still decides whether to call the tool), `memory` and `sessions` **route** onto
the existing commands and inherit their gates, `research` writes through
`mycore.mission`'s own registry lock.

Four commands stay **answered but unpublished**: `/reset`, `/rewind`, `/learn`,
`/forget`. Typing them still works exactly as before; they no longer occupy a
slot in a beginner's menu, because `/sessions` and `/memory` name them in their
own one-line help and in their sub-verbs. The core suite pins this as a
**closed set** — a new command can neither become silently unreachable nor
silently published.

## The inline menu

`/start` and `/help` attach the **top** page; every page ends with a Back row.

| page | rows |
|---|---|
| top | Model · Language / Voice / Status · Help / Version · More |
| model | the configured ids (whitelist positions), then Back |
| lang | one row per discovered pack, then Back |
| voice | 6 personas + custom, then the active persona's tones, then Back |
| more | the ten read-only commands, two per row, then Back |

Every payload is `mm:<kind>[:<arg>]`, re-parsed by one function and re-checked
against the live whitelist / persona table — the button carries a **position**,
never a value the handler then trusts. Each page is asserted to stay inside
Telegram's limits (≤12 rows, ≤8 buttons per row, ≤64-byte `callback_data`) in
its **worst** shape: the Voice page with the `custom` persona and all nine
tones, which is the reason tone rows are capped at four.

Presses are **read-only by construction**: no command reachable from a button
writes a file, spends a token or starts a mission. `More` exists precisely so
those commands do not need a button of their own.

## The Voice page and stale fingers

The persona rows carry `mm:cast:<index>:<fingerprint>` and the tone rows
`mm:tone:<index>[:<fingerprint>]`. The fingerprint is a 4-hex digest of the
persona table (and of the persona's tone list). A press whose fingerprint no
longer matches answers `menu.stale` ("this menu item is no longer valid") and
repaints the page instead of switching to whatever slid into that slot — a
persona table that changed under a stale keyboard can never move the owner's
settings by accident. The check is a pure comparison against the running table;
the log records the reason word only.

A real press writes `cast` + `tone` through the **one** partition gate
(`_write_settings_partition("conversation", …)`), rebuilding the whole block
from the shipped shape first so no sibling field (reply matrix, length ceiling,
language, custom sliders) is ever dropped, and logs `VOICE_SET cast=… tone=…`
— **names only, never a voice id**, never a settings value beyond the two
names. A write never re-publishes the command menu (car N2).

## `/voice` (car N-D)

```
/voice                     read-only: character, tone, wording line, engine, how to change
/voice <character>         switch persona; an unfit tone falls back to the
                           character's first legal tone and SAYS so
/voice tone <tone>         switch tone; an illegal one lists the legal set
/voice custom              points at the console card (voice ids live there)
```

Writes are the same gate as the page, logged `via=voice`. Nothing echoes the
owner's input back: an unknown persona answers the available ones by their
human names, an illegal tone answers that character's legal set. `/voice` with
no argument touches nothing — it is the "what am I sounding like right now"
answer, and the wording line is included because the persona changes the reply
text as well as the sound.

## The usage counter (car N-B)

The adaptive half of this car cannot act on a habit it never noticed, so N-B
ships the **counting** and nothing else: no shortcut is created here, no menu
entry moves yet (that is N-C), and the surface is one read-only board plus the
switches that govern it.

One file, counts only — `<state>/usage/actions.json`:

```json
{"version": 1,
 "actions": {"cmd:image": {"n": 12, "last": 1767000000},
             "tool:generate_image": {"n": 11, "last": 1766999000}},
 "days": {"cmd:image": {"2026-12-08": 3, "2026-12-07": 2}},
 "shortcuts": [],
 "updated": 1767000000}
```

**The vocabulary is closed.** An action id is one of five shapes and never
free text: `cmd:<name>`, `menu:<page>[:<item>]`, `tool:<name>`,
`skill:<slug>`, `panel:<id>`. Anything else is refused with one `USAGE_ERR`
line and **no write**, so a hand-made string can never become a menu entry
later. A runtime name that does not already fit (a skill directory called
`Deep Research`) is *normalized* into a slug instead of being dropped — the
recorded id is still an id, and it is the product's own word, never the
owner's text.

**Nothing the owner typed is ever stored.** No message, no prompt, no file
name, no search term, no chat id — the file holds ids, counts, day buckets and
timestamps, and the card says so in plain words. Nothing finer than a day is
kept for the window (a whole-second `last` says *when* an action ran, never
*what* it was); the day key is `mycore.proactive.day_key`, the one Beijing
clock, so this counter can never disagree with the budget's day cut by eight
hours.

**Four recording points, one line each, never blocking**: the command
dispatcher (`cmd:<name>`), the callback dispatcher (`menu:<page>` /
`menu:cmd:<name>` / `menu:<kind>`), the tool executor on its own `tool_call`
event (`tool:<name>`), and the skill router (`skill:<slug>` — the **TOP1 hit
only**; the two runners-up are context, not habits). Every one of them returns
a dict and swallows its own failures: a read-only state dir, a corrupt file or
a full disk costs one log line, never a turn.

**Bounds everywhere**: ≤200 action ids (least-recently-used dropped, one
`USAGE_DROP reason=lru` line each), a 90-day ring, seven day buckets per
action, ≤6 shortcuts, ≤64 KB, and an atomic `tmp + os.replace` write that
shrinks the table rather than growing past the contract. A corrupt, oversized,
wrong-shape or nesting-bomb file is **reset and announced**, never mistaken
for an empty history.

**The switch is a counter switch.** `mycore.menu.record` ships **on** (a local
count of the owner's own actions is the same trust class as the turn audit);
with it off this module writes *nothing at all* — the mtime does not move, no
log line is produced, and the existing history simply stays where it is until
the owner clears it. `auto_add` ships **off**: acting on a habit is the
proactive half and must be opted into.

### The HABITS card

`GET /api/menu` is loopback and token-free (the same trust class as
`/api/sniff` and `/api/proactive`), and it reads the counter through the very
module the dispatcher writes through — so the board can never print a habit
the file does not hold. It answers the effective config (through the module's
own `safe_config`, so a hand-edited block degrades to the defaults plus one
honest error line), `top (7d)` as `[{action, n}]` (count descending, ties by
the most recent use), `counted`, `updated` and `read_only`; car N-C added the
derived `shortcuts`, the `proposals` and the read-only `preview` beside them.

`POST /api/menu` is Bearer-gated and has **two** actions: `clear`, which
deletes the file itself (no tombstone, no half-empty document) and answers
`{ok, removed, top: [], shortcuts: []}`, and — since car N-C — `delete`, which
forgets one shortcut (`{action: "delete", shortcut: "<template>"}`) and stores
the suppression marker; the board repaints from that answer. The three
switches and three bounds are *not* writable there — they ride the one settings
route like every other partition, so there is exactly one writer per document.

## The derived shortcuts (car N-C)

N-B counts; N-C decides what a count is worth. **Nothing new is measured**: the
derivation reads the same `actions.json`, and it can name only the seven
**templates** of the closed registry below — never an action id, never a
command name the owner typed.

| template | the habits it stands for |
|---|---|
| `image` | `cmd:image`, `tool:generate_image`, `panel:image` |
| `research` | `cmd:research`, `tool:deep_research`, `panel:mission` |
| `status` | `cmd:status` |
| `sessions` | `cmd:sessions`, `cmd:reset`, `cmd:rewind` |
| `memory` | `cmd:memory`, `cmd:learn`, `cmd:forget` |
| `voice` | `cmd:voice`, `menu:voice`, `menu:cast`, `menu:tone` |
| `cron` | `cmd:cron` |

A template's count is the **MAX** over its own claims, never the sum: reaching
the same capability through `/image` and through `generate_image` is **one**
habit, and a button press (`menu:cmd:<name>`, `menu:shortcut`) is deliberately
claimed by nothing, so a tap can never inflate the habit that drew the button.

`derive(state, cfg, now) -> dict` is a **pure** function of one snapshot and
the config (no I/O, no clock read — asserted). Four rules, in order:

1. **decay** — a stored shortcut whose template has not been used for
   `idle_days` (default 30) is dropped, reported with its idle age;
2. **suppression** — a template the owner deleted stays out until its window
   count **doubles** the count it had at the delete, so a delete cannot be
   undone by the next paint;
3. **candidates** — a template whose 7-Beijing-day count reaches `threshold`
   (default 5) is a habit;
4. **membership vs order** — `auto_add` decides whether a habit *joins* the
   file; `auto_rank` decides only the *order* (off = creation order).

Ranking is count descending, then the most recent use, then the name — one
deterministic order, so the same file always paints the same page.

**Propose, don't act.** `auto_add` ships **false**: with the shipped defaults a
habit becomes a one-line proposal on the console card and the file is not
written at all (`sync` is a read; mtime and size unmoved, asserted). Turn it
on and the same derivation persists the shortcut. `sync()` is the **one**
writer of `shortcuts` + `suppressed`, and it writes only when the set actually
changed — a repaint is not a write. Every transition is one line with names and
counts (`MENU_SHORTCUT add=image slot=1 n=6`, `drop=… idle=31d`, `hold=… n=14`,
`MENU_PROPOSE n=1 top=image`) — never content, never an owner string.

Bounds: ≤6 shortcuts (the design's ceiling, independent of `max_shortcuts`), a
`max_shortcuts: 0` that means *never*, and a page that stays inside Telegram's
≤12 rows / ≤64-byte `callback_data`.

### The FREQUENT page

The top page gains at most **one** button — `Frequent`, in its second row —
and only when the acting switch is on **and** the derivation is non-empty
(N12: switch it off and the row is gone again, with nothing else changed). The
page itself is one row per shortcut, labelled from the pack's own
`menu.btn.<template>`, plus the usual Back row.

Each payload is `mm:shortcut:<index>:<4-hex fingerprint>` — a **position**, not
a template name. The handler re-checks the index against the live list and the
fingerprint against the derived one; a mismatch (the list moved under a stale
keyboard) answers `menu.stale`, repaints the top page and **writes nothing**.
A match runs exactly what the shortcut stands for — the same code path as
`mm:cmd:<name>`, i.e. a normal command turn — so a shortcut can never exceed
the command it abbreviates.

`setMyCommands` is **not touched** by any of this (design N2): the derivation
is a page, and a page is not a published command. The suite asserts the
published call is byte-identical with `auto_add` on and off.

### The console: three more lines on the HABITS card

`GET /api/menu` grew `shortcuts` (`[{template, n}]`), `proposals`,
`suppressed` and `preview` — the last one a **read-only picture** of the
FREQUENT page (pack keys only, `tappable: false`), so the card cannot drift
from the bot: both sides read `menu.btn.<template>`.

The card adds the shortcut rows (`Image ×12` + `DELETE`), the proposal line
(only while `auto_add` is off — with it on the shortcuts are real and the line
would be noise) and **PREVIEW MENU**. `DELETE` posts
`{action: "delete", shortcut: "<template>"}` to the same Bearer-gated route:
an unknown template is a shape-only 400 that leaves the file untouched, a real
one stores the suppression marker and answers its own read model. The client
enforces the closed vocabulary too — a template the loaded pack has no word for
is simply not drawn.

## What a hand-edited block does

A malformed `mycore.conversation` block never breaks the page or the command:
`safe_config` returns the shipped defaults plus the parse error, both surfaces
render the shipped cast, and the first write repairs the block. `/voice` then
reports the default while the settings file stays untouched until the owner
actually picks something.

## Standing gates

- `python3 -m mycore.tests.run` → **4875/4875** (the `adaptive_menu` lane: the
  published order and the two caps, the closed unpublished set, both packs
  describing every name, every page inside the transport bounds with a
  re-parsable payload, the More page's ten read-only commands each answering,
  the Voice page's mark/order/row budget, three stale-fingerprint refusals
  that write nothing, a real persona tap writing cast + a legal tone while
  every sibling field survives and no voice id reaches the log, `/voice`'s
  read-only form, both switches, both refusals without an echo, the custom
  hint, and a malformed stored block falling back to the shipped cast)
- **N-B** (`menuusage` lane): the closed vocabulary and its refusals, the
  Beijing day key proven against UTC, the 7-day window as a date range, the
  day and 90-day rings, the 200-id LRU, the 64 KB byte bound, corrupt /
  oversized / wrong-shape / nesting-bomb recovery, the switch that writes
  nothing, `top` ordering and ties, `clear`, the settings grammar, the two AST
  absences, and the four recording points plus the off switch inside the live
  service
- **N-C** (`menuusage` derive lane + the live service): the registry is exactly
  the seven templates, every claim is a legal id, no id is claimed twice, and a
  template's count is a MAX over its claims (a double reach is one habit); the
  threshold-4/5 boundary, the 7-day window as a date range, count-desc-then-
  recency ranking, `auto_rank` off keeping creation order while membership is
  unchanged, the ≤6 ceiling, `max_shortcuts: 0`, and the top-three proposals;
  `derive` proven pure (a snapshot is never mutated, the same snapshot answers
  the same plan, a hostile snapshot is survived) and `sync` proven to write
  **zero bytes** in the shipped propose mode while persisting the shortcut when
  `auto_add` is on (once — a second paint is not a write); the idle drop with
  its age, the delete marker that holds a template until its count doubles, an
  unknown template refused with no write and a repeat delete idempotent; and on
  the live surface: no FREQUENT row without a habit, none with the acting
  switch off, one row (not two) when it is on, the ≤12-row/≤64-byte bounds, one
  row per shortcut with a position + fingerprint payload, the PREVIEW drawing
  the same labels as the page, a tap running the capability and answering in
  the command's own words, a stale fingerprint and an out-of-range slot each
  refused with `menu.stale` and zero writes, and `setMyCommands` byte-identical
  with the switch on and off (N2)
- `python3 tests/web_console_p3.py` → **1001/1001** (the N-C legs: the N-C fields
  on an empty history, a habit reported as a proposal while acting is off and
  as a real shortcut once `auto_add` is on, `GET` never writing the counter
  file, the preview naming the page's own templates, a Bearer-less delete 401,
  five refusals outside the registry that leave the file untouched, a real
  delete answering `{ok, template, n}` with the shortcut gone AND held back, a
  repeat delete idempotent, and the action vocabulary still closed)
- `python3 tests/frontend_touch4.py` → **471/471** (legs NC1–NC14: one row per
  shortcut with its name, count and DELETE, the shortcuts line counting the
  derived list rather than the counters, the proposal naming the habit and its
  frequency while `auto_add` is off and going silent when it is on, PREVIEW
  MENU opening and closing a read-only picture drawn from the pack (no
  buttons, no `callback_data`), DELETE posting `{action, shortcut}` and
  repainting from the answer's own read model, an empty list explaining itself,
  and an unknown template never rendered on the card; both packs carry the new
  copy with the en/zh split asserted)
- locale packs **2527** · `python3 tests/source_lang_check.py` → 0 CJK ·
  `python3 deploy/check_publish.py` → READY (0)
