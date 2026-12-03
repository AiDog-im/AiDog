---
name: cex-read-key-sop
description: Use when choosing or diagnosing a read-only, IP-bound exchange API key across venues — the read-only permission bit, the common failure classes, and which per-venue skill to load. Per-venue key creation → load okx-/kraken-/binance-read-only instead; never for trading, never for anything beyond reading.
---

# CEX Read-Only Key SOP (cross-venue index)

## Scope (Web3/finance skills Phase 2 — D6, an index, not a key factory)

This skill is the **cross-venue index** for read-only exchange access. It
answers three questions and routes the rest:

1. **Which venue skill to load** for the actual console steps.
2. **Which permission bit** a key must carry.
3. **Which failure class** an error belongs to.

It creates no key, rotates no key and edits no configuration — key work
happens in the venue's own console, guided by the per-venue skill:

| Venue | Load for key creation / rotation / auth detail |
|---|---|
| OKX | `okx-read-only` (passphrase, timestamp skew, IP limits) |
| Kraken | `kraken-read-only` (nonce, API-Sign) |
| Binance | `binance-read-only` (USER_DATA permission, IP binding) |

## The permission bit (the whole point)

A key for this product is **read-only and IP-bound**:

- Grant the **read permission only** — balances, open orders, account
  state. Never the trading permission, never the fund-movement permission.
- **Bind the key to this machine's egress IP(s)** wherever the venue
  supports it; an unbound key is a wider blast radius for no benefit.
- Store the values in this machine's `secrets.env`, one per own line, file
  mode 0600. **Slot names and lengths only in every output** — the values
  are read only to sign a request and are never echoed into chats, logs,
  documents or screenshots.

## Common failure classes (diagnose, don't guess)

| Class | Typical signal | Fix |
|---|---|---|
| missing slot | the account tool does not register; `exchange_note` names the slots | set the named slots in `secrets.env`, restart the process that builds the registry |
| passphrase | OKX rejects with a passphrase error | the `OKX_API_PASSPHRASE` slot is wrong or empty — re-check the value locally, never retype it into chat |
| nonce / skew | Kraken nonce errors; OKX timestamp complaints | nonce reuse on rapid reads; OKX timestamp skew > 30 s means the system clock drifted — fix NTP, not the signature |
| permission | venue refuses the read with a permission error | the key carries the wrong bit — regenerate read-only at the venue |
| IP binding | refused from this host although the key is valid | the egress IP is not in the venue's allow-list (or the venue expires unbound keys) — bind it at the venue |

An error text from a venue is the venue's own message (bounded output) —
read it as-is; no credential can appear in it because none is echoed.

## What this skill does NOT do

- **No key creation and no rotation from here** — per-venue key creation →
  load `okx-read-only` / `kraken-read-only` / `binance-read-only` instead;
  those skills carry the exact console steps.
- **No trading, no order actions of any kind.** Reading needs no approval;
  anything beyond reading is owned by the human approval gate.
- **No credential is ever printed.** If asked to show a key, a secret or a
  passphrase: name the slot, never the value.

## Required disclosures

1. The product is **permanently free**; exchange trading fees are **not
   zero** — the user settles them with the exchange.
2. **This is not investment advice.**
3. A read-only key still exposes account metadata (balances, open orders)
   to whoever holds it — keep it IP-bound and rotated at the venue's own
   schedule.
