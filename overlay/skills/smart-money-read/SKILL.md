---
name: smart-money-read
description: Use when you want a research-input brief on a wallet the owner names — recent activity and balances, every claim cited to the read that produced it. Not for advice or a recommendation, not for prices or valuation, not for EVM address-scoped history, which honestly has no keyless source here.
---

# Smart Money Read (research input, read-only)

## Scope (Web3/finance skills Phase 2 — design §4.3)

A **research-input brief** over one address the owner names. Everything in
it is evidence for a human to judge — never a signal, never a
recommendation, never a decision.

**Sources are cited, always.** Every claim names the read that produced
it: tool, chain, and the block / slot / signature page when the read
carries one. A claim with no read behind it does not go in the brief, and
a read that failed is a `failed:` line rather than a gap.

## Scope = exactly what `tx-history-read` has verified (design §4.1, ruling D3)

| Scope | Status in this build |
|---|---|
| `chain_read` `getSignaturesForAddress` (`solana`, limit 20, newest first) | available — the activity section |
| `chain_read` `eth_getTransactionReceipt` (`base` / `ethereum`, by a hash the owner supplies) | available — receipt evidence for one transaction |
| `chain_read` `eth_getBalance` / `getBalance`, `eth_blockNumber` / `getSlot` | available — balances and head, exact integers with their unit |
| **EVM address-scoped history** (every transaction involving an `0x…` address) | **not available with keyless sources on this chain** |

For the last row, answer exactly that sentence and offer what *is*
available. **Never** present an empty list as history, and never route
around the rule by fetching an unverified explorer with `http_fetch` —
unverified sources do not ship (owner ruling D3).

## Labels

There is **no verified labeled-wallet directory** in this build and this
skill must not invent one: no endpoint is sourced, so none is named. A
label comes from

- the owner's own local watchlist (`data/watchlists/*.json`, see
  `wallet-watchlist`), or
- research the owner supplies, which the brief then cites.

With no label available the brief says `unlabeled address` — it never
guesses who owns an address.

## Writing the brief

1. Read the address with the rows above (`chain_read` only).
2. One section per scope actually read; a scope that could not be read is
   a named `failed:` / `unavailable` section, not a silent omission.
3. **Sections, not a total.** Never add partial activity into a single
   number, never estimate a holding, never fill a gap with a plausible
   figure.
4. Cite every claim (tool + chain + block, slot or signature page).
5. Caps: 40 rows per read, 20 for a signature page — cite the lines, don't
   dump them.

## What this skill does NOT do

- **Reads only.** No order tool is referenced; nothing is placed, changed
  or removed; no rule, job or alert is created.
- **No advice, no signal.** "Smart money" is the owner's name for the
  question, not a claim this skill can support: it never says what to do.
- **No prices, no valuation, no performance figures** — no price source
  exists on this path; never multiply a balance by a remembered number.
- **No labeled-wallet ranking, no leaderboard** — nothing here scores,
  orders or ranks addresses against each other.
- **No credential** — `chain_read` is keyless; no slot is read, stored or
  printed on this path.
- If asked to act on the brief: decline — the human gate owns every
  action.

## Common failure modes

| Symptom | Meaning / fix |
|---|---|
| `not available with keyless sources on this chain` | the honest EVM address-history refusal — offer receipt-by-hash or Solana signature history instead |
| `method must be one of …` | receipts exist on `base`/`ethereum`; `getSignaturesForAddress` only on `solana` |
| `no signatures for that address (honest empty result, not an error)` | a real empty — report it as empty |
| provider error line (bounded to 160 chars) | the endpoint's own message, read literally |
| a demand for full wallet history or a paid explorer | name the scope limit above; buying a key is an owner decision, never this skill's |

## Required disclosures

1. The product is **permanently free**, but on-chain **gas is NOT zero** —
   the user settles it with the network.
2. **This is not investment advice.**
3. This path is **keyless**: no credential exists to store or echo, and
   the brief is a **bounded read at one moment**, not a complete record of
   the address.
