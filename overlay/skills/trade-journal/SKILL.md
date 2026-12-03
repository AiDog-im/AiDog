---
name: trade-journal
description: Use when annotating executed plans into a local trade journal or summarizing a period — every entry is checked against exchange_plans, and an unknown plan id is reported as not found. Not for placing or changing anything, not for valuation or prices, not for on-chain records.
---

# Trade Journal (local annotation of executed plans)

## Scope (Web3/finance skills Phase 2 — D6, local data write)

This skill annotates plans that already went through the product's own
approval path into a **local journal file**, and summarizes a period on
request. The journal is data, not a capability: it never moves anything and
is never published or exported.

## The journal file — `data/trade-journal/<period>.json`

Written through the existing `write_file` path (local data, never uploaded):

```json
{"version": 1, "entries": [
  {"plan_id": "a1b2c3", "venue": "okx", "symbol": "BTC-USDT",
   "side": "buy", "qty": "0.001", "price": "95000", "note": "",
   "ts": "2026-12-03T09:00:00+08:00"}
]}
```

- `period` is the journal's own bucket (for example `2026-12`); entries are
  **append-only within a period** — never rewrite history in place.
- Bounds: at most **40 entries per period file**; beyond that start the
  next period. A malformed file is an honest parse error with repair
  instructions — write nothing until it is fixed.

## Where an entry comes from (checked, never invented)

1. List the stored plans with `exchange_plans action=list` — that call
   **lists only**; it is the sole `exchange_plans` action this skill uses.
2. Annotate the rows worth journaling (typically `status: executed`, with
   `order_id` and `executed_at` present; the owner may ask for any other
   status to be noted).
3. **Every `plan_id` must exist in that listing.** An unknown id yields
   `not found` — no phantom entry, no guessed venue, no guessed price.
4. Fields are copied from the plan row exactly (qty, price, symbol, side,
   venue); a field the plan does not carry is written as an empty value
   and stated as absent, never filled from memory.

**Recent fills are not exposed by this product's read surface** — the
journal records plans and their observed status, not a fill list. If asked
for fills, say that honestly instead of reconstructing them.

## Summarizing a period (on request)

- Read the period file and report: entry count, per-venue breakdown, and
  any rows whose plan id no longer resolves — labeled as such.
- An empty or absent file is an honest `no entries for <period>` — never a
  fabricated zero-sum performance line.
- A **periodic** summary is opt-in exactly like the alert job: create a
  `cron` job only on explicit owner request, interval floor **30 minutes**
  (`every 30m` at the shortest, `daily` is typical), `catchup=off`, one job
  only, no retry storms.

## What this skill does NOT do

- **No order path.** It never instructs a prepare or an execute call —
  the journal is written after the fact from listings. Placing, approving
  and sending stay behind the console approval gate owned by the exchange
  module — this skill adds no second gate and bypasses none.
- **Local write only**: `write_file` under `data/trade-journal/`. No
  venue write, no network call of its own, no new settings key.
- **No valuation**: no prices are computed and no P&L total is invented —
  the journal stores what the plan stored.
- **No credential**: `exchange_plans` reads are slot-gated but print no
  values; the journal file contains plan fields only, never a slot value.

## Common failure modes

| Symptom | Meaning / fix |
|---|---|
| `not found` for a plan id | the id is not in `exchange_plans action=list` — check the id; never create the entry anyway |
| account tools absent + `exchange_note` | no CEX slot set configured — the journal can still be read, but there are no plans to annotate yet |
| journal parse error | a hand edit broke the JSON — repair per the message before appending; nothing is written until it parses |
| more than 40 entries in one period | start the next period file — the bound is a refusal, not a silent rollover |

## Required disclosures

1. The product is **permanently free**; exchange trading fees are **not
   zero** — the user settles them with the exchange.
2. **This is not investment advice.**
3. The journal is a **local record of stored plans**, not a broker
   statement and not a performance report.
