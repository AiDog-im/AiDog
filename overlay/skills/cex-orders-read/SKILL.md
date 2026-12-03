---
name: cex-orders-read
description: Use when you need open spot orders listed across the configured OKX, Kraken and Binance accounts in one pass — one labeled section per venue. Not for balances (cex-balance-read), not for recent fills, which this path does not expose, not for per-venue auth diagnostics (load okx-/kraken-/binance-read-only), not for any order action.
---

# CEX Orders Read (cross-venue composition)

## Scope (Web3/finance skills Phase 2 — D6, composition, not duplication)

One **read-only** pass over the three CEX order surfaces this product has:

- `exchange_orders {venue: "okx"}` / `"kraken"` / `"binance"` — one call per
  venue, **one section per venue**, each labeled with its venue and the tool
  line it came from.
- The listing is **open spot orders only** — that is exactly what the tool
  returns (`no open spot orders` is its honest empty line).
- **Recent fills and trade history are not exposed on this path.** Say so
  plainly when asked; never reconstruct a fill list from memory or from a
  venue page you did not read.

Per-venue auth and key material stay in `okx-read-only` /
`kraken-read-only` / `binance-read-only` — this skill composes the reads,
it does not repeat them.

## Slot gate (fail-closed)

- At least one CEX slot set must exist or the account tools do not
  register; the registry then carries `exchange_note` naming exactly which
  slots are missing.
- **A venue without slots omits its section with that honest note** —
  never an empty-looking order list, never an invented row.
- Slots are read only to sign a request. **Slot names and lengths only**,
  never a value — not in a section, not in an error, not in a log.

## Composing the report

1. For each of `okx`, `kraken`, `binance`: call `exchange_orders`.
2. Tool absent → section = `not configured —` plus the registry's
   `exchange_note` text.
3. Call failed → section = `failed: <honest error>`, labeled `failed`.
4. `no open spot orders` is an honest empty section, quoted as-is.
5. Output cap is 40 rows per venue call — cite the lines, don't dump them.

**Sections, not a merged book.** A partial report says which sections are
missing or failed; it never presents an incomplete pass as the full picture.

## What this skill does NOT do

- **Reading only.** This skill lists; no tool here can act on an order, and
  none is added. The order path itself is owned by the exchange module
  behind the console approval gate — this skill adds no second gate and
  bypasses none, and it never instructs that path as a workflow.
- No balances (use `cex-balance-read`), no prices, no valuation, no
  trade-history reconstruction.
- No credential is ever printed; if asked for a key or a secret, decline
  and name the slot, never the value.

## Common failure modes

| Symptom | Meaning / fix |
|---|---|
| tool absent and `exchange_note` starts with `exchange account tools not configured:` | slots missing for that venue — set the named slots in `secrets.env`, own lines, mode 0600; names only |
| `… not configured (set …)` error at call time | the registry was built while a slot existed and it is gone now — re-check the file, then rebuild/restart |
| venue `HTTP 401` / `403` | key rejected, revoked, or not read-only / not IP-bound — see that venue's skill |
| provider error text (bounded to 160 chars) | the venue's own message, read as-is — no credential can appear in it because none is echoed |

## Required disclosures

1. The product is **permanently free**; exchange trading fees are **not
   zero** — the user settles them with the exchange.
2. **This is not investment advice.**
3. Open orders are **as reported by each venue at read time** — a snapshot,
   not a commitment that anything will execute.
