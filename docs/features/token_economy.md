# Token economy — answer state questions for free, load tool schemas on demand

Status: shipped in car A-5, 2026-12-08. Design authority and the adjudication
record: [../design/token_economy_design.md](../design/token_economy_design.md).

Car A-2 measured what a missing seam costs: *"check my OKX balance"* took
**22 tool calls, 114k input tokens and 92 seconds** before the answer was
"there is no such tool and no credential". Both facts were free — the tool
registry knows which tools exist, `mycore.exchanges.catalog()` knows which
venue lacks which slot. Car A-5 spends nothing on questions like that.

## Three prices for three kinds of question

| Tier | What it covers | Cost |
|---|---|---|
| **Zero token** | which tools exist · is a credential present · which version/model is running · what today cost | **0 model calls** |
| **Small token** | reasoning that still needs a bounded roster | one call + one digest block |
| **Full token** | live data (prices, balances, files) and every action | unchanged |

## The zero-token lane

`mycore.tokenecon.try_answer()` answers a **closed set of four kinds** —
`tools`, `slots`, `runtime`, `usage` — from directories that already exist:

- the tool registry (names + one-line descriptions);
- `mycore.exchanges.catalog()` / `missing_slots()` — venue readiness and the
  **names** of absent slots (a value never leaves `mycore.envslots`);
- `VERSION` + the effective model id;
- `mycore.meter.read(days=1)` — counts only.

It runs on **both chat legs** (the Telegram pipeline and the console's
`POST /api/chat`) before the model is called, and it is honest about it:

- every reply ends with *"(answered from local facts — no model call, no
  tokens)"*;
- every reply logs one line — `ZERO_TOKEN kind=… calls_saved=1 ...` on the
  service, `ZERO_TOKEN kind=… calls_saved=1 origin=console` on stderr for the
  console — so a later audit can point at the turn that spent nothing;
- the exchange is persisted as an ordinary row pair, so the transcript and
  `/sessions` stay truthful.

**It refuses rather than guesses.** The lane only fires on textbook phrasing
in either language, only under 140 characters (`max_chars`), never on a
command, and never when the message also asks for work (`set / add / create /
delete / remove / buy / sell / place / send / install / restart` and their
Chinese equivalents). A **live** question about a venue is answered here only
when that venue really is missing its slots — a configured OKX balance goes to
the model, because a balance is data, not a fact about the machine.

The one switch is `mycore.tokenecon.zero_token` (ships **on**); off returns
the turn to the model exactly as before this car.

## The capability snapshot (small token)

`mycore.tokenecon.digest()` adds one bounded block to the system stack, right
before the existing `[runtime facts]` slot:

```
[product] capability snapshot (local facts — never probe these with tools):
exchanges: NOT configured: OKX (set OKX_API_KEY, OKX_API_SECRET, OKX_API_PASSPHRASE) …
keyless public sources: Jupiter, Velora, Hyperliquid, dYdX Indexer, GMX, Public RPC
runtime: version 0.5.136 · model …
usage today (UTC): 12 model calls · 31k input · 4k output
rule: answer from these facts; spend tool calls only on LIVE data (prices, balances, files) or an action
```

It is the direct answer to the probing loop: the model no longer needs a tool
call to learn that a credential is absent. With lazy schemas on it also lists
every tool name (the schemas then carry only the core set).

## Two-stage tool schemas (small token)

`ToolRegistry.set_lazy()` narrows the advertised `tools` payload to the
file/shell/search/discovery core (`read_file`, `write_file`, `edit_file`,
`send_file`, `run_bash`, `grep`, `glob`, `http_fetch`, `skill_route`,
`settings`, `tool_search`); the new **`tool_search`** meta-tool takes
`names=[...]` and returns those schemas, enabling them for the rest of the
turn. `loop.run_turn` rebuilds the payload every iteration, so iteration 2
advertises what iteration 1 loaded.

Measured on this tree (26 registered tools): **15,183 chars ≈ 3.8k tokens per
call → 3,718 chars ≈ 0.9k**, and with the roster digest **~1.7k** — a 55 %
cut of the per-call schema cost. Over the 22-call stress turn that is
**83.5k → 37.7k tokens** of schema alone.

Two safety rules make it non-lossy:

- a **direct call to a known-but-unadvertised tool still dispatches** (a
  hidden schema is a token decision, never a gate) and re-advertises it;
- a registry at or below `lazy_min_tools` (8) is **never narrowed**, so a
  small install pays nothing.

## Settings

```json
"mycore": {"tokenecon": {"zero_token": true, "digest": true,
                         "lazy_tools": true, "lazy_min_tools": 8,
                         "max_chars": 140}}
```

Grammar: `mycore.tokenecon.parse_config` (booleans, `lazy_min_tools` 1..200,
`max_chars` 40..400; an unknown field or a wrong type is refused with a
shape-only message that never echoes the value). A hand-edited garbage block
collapses to these defaults through `safe_config`. `GET /api/capabilities`
reports the live switches (as `economy.enabled` + the other three) plus the
process-local counters of what the lane answered — counts and kind names
only, never a question and never a reply.

## The console card

`#tokeneconCard` on the SENSE view (right after HABITS) is a **savings
board**: the counters the process itself answered (`answers`, `saved_calls`,
`by_kind` — kind names and counts, never a question and never a reply) plus
the three switches, which write the WHOLE `mycore.tokenecon` block through
the one settings route so the two bounds survive a toggle. The card owns its
own SAVE (the view is outside the Settings sticky bar); an unreadable read
model keeps the dash instead of inventing a saving, and the note says the
counters are process-local and are not a claim about a provider's bill.

## Standing gates

- `python3 -m mycore.tests.run` → **4898/4898** (the `tokenecon` lane: the
  grammar with its nine refusals and the zero-value-echo rule, `safe_config`
  naming the field, the closed classifier (eleven positives in both
  languages, nine refusals including action verbs, a long brief, a command
  and a mixed request) and the switch turning it off; the answers from local
  facts only — the roster, the runtime line, the usage line, an inactive
  meter reported rather than guessed, the missing-slot answer naming slots
  and never a value, and a live read of a **configured** venue falling
  through; the digest with venue readiness, the no-probe rule and the roster
  only in lazy mode; the two-stage schemas — payload down by more than half,
  the discovery tool always advertised, `tool_search` enabling, a hidden tool
  still dispatching and re-advertising, an unknown name reported, disarm
  restoring, a small registry never narrowed — with the loop proving call 2
  advertises what call 1 loaded; the two turn seams arming and disarming
  exactly once; and the live Telegram leg: a state question answers with
  zero model calls and one `ZERO_TOKEN` line while the exchange is persisted,
  and a real question still reaches the model exactly once)
- `python3 tests/web_console_p3.py` → **1005/1005** (the console legs: a state
  question answers with `iterations=0` / `tool_calls=0` and the roster in
  `done.text` while the fixture model would have said "pong", the exchange is
  persisted as an assistant row, and `GET /api/capabilities` reports the
  read-only `economy` lane with its counters)
- `python3 tests/frontend_touch4.py` → **471/471** (unchanged — this car adds
  no console control; the lane is a chat behaviour, the switches ride the
  settings document)
- Standing numbers: core **4559** · smoke **933** · packs **2536** · modules
  **73** · capability docs **61** · LOC **47.7k**.
