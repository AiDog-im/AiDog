---
name: cex-balance-read
description: Use when you need one combined balance view across the configured OKX, Kraken and Binance accounts — one labeled section per venue, composed from the slot-gated read. Not for a single venue's key or auth diagnostics (load okx-/kraken-/binance-read-only), not for on-chain balances (chain-balances-read), not for any order action.
---

# CEX Balance Read (cross-venue composition)

## Scope (Web3/finance skills Phase 2 — D6, composition, not duplication)

One **read-only** pass over the three CEX account surfaces this product has:

- `exchange_portfolio {venue: "okx"}` / `"kraken"` / `"binance"` — one call
  per venue, **one section per venue**, each section labeled with its venue
  and the tool line it came from.
- Venue-specific key material and auth diagnostics stay in
  `okx-read-only` / `kraken-read-only` / `binance-read-only` — this skill
  composes them, it does not repeat them.

The nine-venue catalog is already one contract: `exchange_markets` covers
all nine venues keyless, and the six `exchange_*` tools are the single
order/read surface. This skill sits on top of the three **account** reads,
which are the only venues with an account surface here — chain venues are
public market sources and answer an honest error naming that.

## Slot gate (fail-closed)

- At least one CEX slot set must exist or the account tools do not
  register; the registry then carries `exchange_note` naming exactly which
  slots are missing.
- **A venue without slots omits its section with that honest note** —
  never a zero balance, never an invented row, never a silent skip.
- Slots are read only to sign a request. **Slot names and lengths only**,
  never a value — not in a section, not in an error, not in a log.

## Composing the report

1. For each of `okx`, `kraken`, `binance`: call `exchange_portfolio`.
2. Tool absent → section = `not configured —` plus the registry's
   `exchange_note` text (it names the missing slots).
3. Call failed → section = `failed: <honest error>` (bounded by the tool),
   labeled `failed`.
4. `no non-zero balances` is an honest empty section, quoted as-is.
5. Output cap is 40 rows per venue call — cite the lines, don't dump them.

**Sections, not a total.** This skill never sums venues into one number. A
partial report says which sections are missing or failed instead of adding
up whatever it happens to have; venue-reported USD equivalents are quoted
per venue exactly as the venue printed them, never recomputed.

## What this skill does NOT do

- **Reading only.** No order tool is referenced; nothing is placed, changed
  or removed. Order placement stays behind the console approval gate owned
  by the exchange module — this skill adds no second gate and bypasses none.
- No on-chain balances (use `chain-balances-read`), no prices, no
  valuation, no trade history.
- No credential is ever printed; if asked for a key or a secret, decline
  and name the slot, never the value.

## Common failure modes

| Symptom | Meaning / fix |
|---|---|
| tool absent and `exchange_note` starts with `exchange account tools not configured:` | slots missing for that venue — set the named slots in `secrets.env`, own lines, mode 0600; names only, never paste values anywhere else |
| `… not configured (set …)` error at call time | the registry was built while a slot existed and it is gone now — re-check the file, then rebuild/restart |
| venue `HTTP 401` / `403` | key rejected, revoked, or not read-only / not IP-bound — see that venue's skill for the permission bit |
| provider error text (bounded to 160 chars) | the venue's own message, read as-is — no credential can appear in it because none is echoed |

## Required disclosures

1. The product is **permanently free**; exchange trading fees are **not
   zero** — the user settles them with the exchange.
2. **This is not investment advice.**
3. Balances are **as reported by each venue at read time** — a snapshot,
   not an appraisal.
