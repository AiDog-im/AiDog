---
name: wallet-alert-rules
description: Use when you want a local, read-only alert rule that polls a wallet's on-chain balance or the chain head on a schedule and surfaces a message when a threshold is crossed. Not for placing orders or moving funds, not for prices or valuation, not for any unattended action — alerts surface, they never act.
---

# Wallet Alert Rules (read-only observation, opt-in)

## Scope (Web3/finance skills Phase 2 — D4, skill + cron, zero code)

This skill maintains **declarative alert rules** in a local file and
evaluates them by polling **read-only** data on a schedule. The evaluation
strategy is the adjudicated D4 option A: a skill plus the existing `cron`
primitive. There is no evaluator module, no new tool, no new settings key
and no new credential — by design.

**Alerts surface, they never act.** No rule may ever trigger an order, a
transfer or a signature: no code path here can, and hunting for one that
could is the wrong move.

## The rules file — `data/watchlists/rules.json`

Local data, written through the existing `write_file` path. Never uploaded,
never published, never copied into a log:

```json
{"version": 1, "rules": [
  {"address": "<wallet>", "chain": "base", "metric": "chain_balance",
   "op": "gt", "threshold": "1000000000000000000", "direction": "any"}
]}
```

| Field | Closed grammar (the error names the rule) |
|---|---|
| `chain` | `base` \| `ethereum` \| `solana` — the `chain_read` grammar |
| `metric` | `chain_balance` (native balance: wei / lamports) · `chain_head` (block number / slot) |
| `op` | `gt` \| `gte` \| `lt` \| `lte` |
| `threshold` | integer as a **string** — exact, never a float, never a rounded value |
| `direction` | `any` = compare the current value · `up` / `down` = compare the change since the previous observation |
| `address` | `0x` + exactly 40 hex chars (EVM) · base58, 32–44 chars (Solana) |

- Bounds: **at most 50 rules**. Exceeding it is a refusal, not a truncation.
- Previous observations for `up` / `down` rules live in
  `data/watchlists/rules_state.json` — local like the rules themselves.
- **Malformed file → honest parse error with repair instructions and
  zero rules evaluated** — fail closed, never a partial guess.

## Default OFF — opt-in only

The product ships **no alert job**. Create the polling job only on explicit
owner request (opt-in), and say plainly what will be created before creating
it. One job only: run `cron action=list` first and never stack a duplicate.

## The polling job (bounded)

- `cron action=create spec="every 30m" kind="prompt"` — interval floor is
  **30 minutes** (`every 30m`), so at most **48 evaluations per day**;
  longer intervals (`every 2h`, `daily 08:00`) are equally fine.
- Set `catchup=off` on the job: a missed window is skipped, never fired
  late — downtime must not turn into a burst of evaluations.
- The prompt names this file and asks for one evaluation pass plus the
  alert lines in the reply.
- **No retry storm**: a failed read is reported once for that rule in that
  run; do not queue manual runs in a loop and do not create a second job to
  "try harder".
- When the owner stops the feature: `cron action=pause` (or `action=delete`).

## Evaluating one run (read-only)

1. Read the rules file. Unreadable or malformed → reply
   `not evaluated: <parse error + repair instructions>` and stop.
2. Per rule, read the current value with `chain_read` only:
   - `chain_balance` → `eth_getBalance` (EVM, wei) / `getBalance`
     (Solana, lamports)
   - `chain_head` → `eth_blockNumber` / `getSlot`
   Integers are exact: keep the unit in the sentence, never round, never
   convert with float arithmetic.
3. Compare per the rule. `direction: any` compares the current value;
   `up` / `down` compares `|current − previous|` and requires the sign to
   match. The first observation of an `up` / `down` rule records the value
   and replies `not evaluated (no previous observation yet)` — never a fire.
4. A rule whose source is unavailable, whose field is outside its enum, or
   whose `direction` / `op` combination cannot be satisfied reports
   **`not evaluated (<reason>)`** — never silently skipped, never "ok",
   never a fabricated number.

## Reporting (what leaves this skill)

- The prompt run's reply is delivered through the existing delivery path to
  the chat that created the job (console or Telegram) — no new channel, no
  new seam.
- Each alert line carries: rule index, chain, metric, comparison, observed
  value with unit, threshold, and the run timestamp.
- **Never echo the address**, the rules file contents, a key or any other
  private payload into the reply or into a log — the rule index identifies
  the rule; the owner can open the local file.
- Nothing fired → reply `no alerts` — an honest empty, not a summary
  invented to look complete.

## What this skill does NOT do

- **Reads only.** It uses `chain_read`, `read_file`, `write_file` (local
  files) and `cron`. No order tool exists in this skill; nothing is placed,
  changed or removed anywhere.
- **No prices, no valuation** — no price source exists on this path; never
  multiply a balance by a remembered price.
- **No credential** — `chain_read` is keyless; no slot is read, stored or
  printed on this path.
- If asked to act on an alert (trade, move, approve): decline — the alert
  only surfaces; the human gate owns every action.

## Required disclosures

1. **This is not investment advice.**
2. Alerts are **best-effort observation**: a paused service or a skipped
   window means a rule was not evaluated — the reply says so, never "ok".
