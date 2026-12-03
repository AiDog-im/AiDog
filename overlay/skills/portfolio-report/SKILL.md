---
name: portfolio-report
description: Use when you want one report across the configured OKX, Kraken and Binance accounts and one chain address — one labeled section per source, each marked with the read it came from. Not for prices or valuation or a summed total, not for per-venue key diagnostics (load cex-read-key-sop), not for any action on an account.
---

# Portfolio Report (composed, read-only)

## Scope (Web3/finance skills Phase 2 — design §4.3)

One **composed** report: CEX sections from the slot-gated account reads,
plan rows from the plan ledger, chain sections from `chain_read`. Zero new
code — no module, no new tool, no settings key, no credential, and no
price source anywhere on this path.

| Section | Source read | Rule |
|---|---|---|
| `ceX: okx` / `kraken` / `binance` | `exchange_portfolio {venue}` | one section per venue, composed exactly as `cex-balance-read` composes them |
| `plans` | `exchange_plans action=list` | the plan ledger as `trade-journal` reads it — reference rows only |
| `chain: <chain>` | `chain_read` `eth_getBalance` / `getBalance` (+ `eth_blockNumber` / `getSlot` when asked) | the owner names the chain and the address |

## Fail-closed sections (design §4.3)

- **A missing slot omits the section** and the registry's honest
  `exchange_note` text is quoted in its place (it names the missing
  slots) — never a zero balance, never an invented row, never a silent
  skip.
- **A failed probe marks the section `failed`** and carries the honest,
  tool-bounded error.
- A venue that answers `no non-zero balances` is an honest empty section,
  quoted as-is.
- **Sections, not a total — and no fabricated total.** A partial report
  says which sections are missing or failed instead of summing what it
  happens to have: there is no line in this skill that adds sections
  together. Venue-reported USD equivalents are quoted per section exactly
  as the venue printed them, never recomputed, and a chain balance is
  never priced.

## Bounds and honesty

- 40 rows per call (20 for a signature page) — cite the lines, don't dump
  them.
- Exact integers keep their unit (wei / lamports / the venue's own
  figures): never round them, never convert them with float arithmetic.
- **Slot names and lengths only** — never a value, not in a section, not
  in an error, not in a log.
- Reply lines are keyed by **section label**; no address and no key is
  echoed into a reply or into a log.

## What this skill does NOT do

- **Reads only.** No order tool is referenced; nothing is placed, changed
  or removed; this skill adds no approval gate and bypasses none.
- **No prices, no valuation, no allocation percentages, no performance
  figures** — a snapshot of what each source reports at read time, nothing
  computed from it.
- **No per-venue key or auth diagnostics** — load `cex-read-key-sop`
  (which routes to `okx-` / `kraken-` / `binance-read-only`).
- **No token-level holdings and no NFTs** — `token-positions-read` owns
  the former; this skill reports a native chain balance only.
- **No trade history** — `exchange_orders` / `cex-orders-read` own open
  orders; a section that cannot be read says so.
- If asked to act on the report: decline — the human gate owns every
  action.

## Common failure modes

| Symptom | Meaning / fix |
|---|---|
| `exchange account tools not configured: …` | no CEX slot set exists — quote that `exchange_note` as the omitted-section text, never a zero |
| section `failed: <bounded error>` | that venue's probe failed — keep the section marked failed, do not drop it |
| `no non-zero balances` | honest empty section, quoted as-is |
| `chain must be one of base\|ethereum\|solana` / address grammar errors | closed grammar — fix the value, don't guess |
| provider error line (bounded to 160 chars) | the venue's own message, read as-is; no credential can appear in it because none is echoed |

## Required disclosures

1. The product is **permanently free**; exchange trading fees are **not
   zero** — the user settles them with the exchange, and on-chain **gas is
   NOT zero** — the user settles it with the network.
2. **This is not investment advice.**
3. Sections are **as reported by each source at read time** — a snapshot,
   not an appraisal, and never a summed position.
