---
name: wallet-watchlist
description: Use when you keep a named list of wallet addresses and want a bounded read-only snapshot of their on-chain balances or the chain head on request — one labeled line per entry. Not for prices or valuation, not for scheduled alerts (wallet-alert-rules), not for transaction history (tx-history-read), not for any action on a wallet.
---

# Wallet Watchlist (read-only observation)

## Scope (Web3/finance skills Phase 2 — design §4.3 / §6)

A **local, read-only** list of named addresses plus a bounded chain-read
pass over it on request. Zero new code: no module, no new tool, no
settings key, no credential — the file is data and every read goes through
the existing `chain_read`.

**Local data only.** `data/watchlists/<name>.json` never leaves the
machine: never uploaded, never published, never pasted into a reply or a
log (design §6).

## The watchlist file — `data/watchlists/<name>.json`

```json
{"version": 1, "updated": "2026-12-03T00:00:00Z",
 "entries": [{"label": "treasury", "chain": "base", "address": "0x…"}]}
```

| Field | Closed grammar (the error names the field) |
|---|---|
| `version` | integer, `1` |
| `updated` | ISO-8601 timestamp of the last local write |
| `chain` | `base` \| `ethereum` \| `solana` — the `chain_read` grammar |
| `label` | free text, unique inside the file; no personal identifier if the file is ever shared |
| `address` | `0x` + exactly 40 hex chars (EVM) · base58, 32–44 chars (Solana) |

- Bound: **at most 100 entries** per file. Exceeding it is a refusal, not
  a truncation.
- The file is written only through the existing `write_file` path — a
  local data write, never a capability of its own.

## Reading it

1. `read_file` the named watchlist. Missing file → `not found` naming the
   expected path — never an empty list pretending to be a watchlist.
2. **Malformed file → honest parse error with repair instructions and
   zero entries read** — fail closed, never a partial guess.
3. An unknown label → `not found`. The label identifies the entry; do not
   fall back to a near match.
4. Snapshot on request = one bounded `chain_read` pass: `eth_getBalance`
   (EVM, wei) / `getBalance` (Solana, lamports) per entry, plus
   `eth_blockNumber` / `getSlot` once when the owner wants liveness.
5. One line per entry, **capped at 40 rows**. A longer watchlist is read
   in labeled batches on the owner's request — never silently cut.

## Honest answers

- RPC timeout or a JSON-RPC error → an honest ERROR line for that entry,
  **never a fabricated zero**; an unavailable source reads `unavailable`.
- `balance=0 wei` is a real zero, not a missing result.
- **No prices, no valuation** — no price source exists on this path; never
  multiply a balance by a remembered number.
- Reply lines are keyed by **label + chain**; the addresses stay in the
  local file (the owner opens it). No address, no key and no file contents
  are echoed into a reply or into a log.

## What this skill does NOT do

- **Reads only.** It uses `chain_read`, `read_file` and `write_file` (local
  files). Nothing is placed, changed or removed anywhere outside this
  machine, and no rule or job is created — that is `wallet-alert-rules`.
- **No scheduling** — a snapshot happens when the owner asks for one.
- **No transaction history, no token holdings** — `tx-history-read` and
  `token-positions-read` own those scopes.
- If asked to act on an entry (send, swap, approve): decline — no setting
  permits it, and hunting for one is the wrong move.

## Common failure modes

| Symptom | Meaning / fix |
|---|---|
| `not found: data/watchlists/<name>.json` | no such file — create it with the schema above, or check the name |
| parse error naming a line + repair instructions | malformed JSON or a field outside the grammar — fix the file, then re-read; **zero entries were read** |
| `label '<x>' not found` | the label is not in that file — list the labels first, don't guess |
| `chain must be one of base\|ethereum\|solana` | closed grammar on purpose |
| `needs address as 0x + 40 hex` / `needs a base58 address` | malformed address — fix the value, don't trim or pad it |
| provider error line (bounded to 160 chars) | the endpoint's own message, read literally; no credential can appear in it because none exists |

## Required disclosures

1. The product is **permanently free**, but on-chain **gas is NOT zero** —
   the user settles it with the network.
2. **This is not investment advice.**
3. A snapshot is **one bounded read at one moment**, not a ledger: what the
   file does not list is not watched.
