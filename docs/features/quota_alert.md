# The 70% warning — a budget says it is nearly gone before it stops the dog

Status: shipped in **0.5.181** (2026-12-15). Module: `mycore/quota.py`
(stdlib only) reading `mycore/leash.py`; delivery through `mycore/sniff.py`.
Tests: core `test_quota` (22 legs), smoke `/api/control` percent legs,
frontend `test_budget_near` (OQ-1…OQ-7).

**The defect.** The guardrails already refuse a new turn when a daily limit
is reached, and the console already drew the rings — but nothing ever said
"you are at 74%". A person met the wall, not the warning. The spend was
never unknown; the *sentence* was missing.

## The contract

| Item | Value |
|---|---|
| Threshold | `mycore.leash.NEAR_RATIO = 0.7` (re-exported as `mycore.quota.THRESHOLD`) — the owner's own number, a module constant, not a setting |
| What 70% does | **nothing is refused.** `leash.gate` is untouched: it still refuses only at `over` (>100%). `near` is an announcement |
| States | `off` · `ok` · `near` (≥70%) · `over` (>100%) · `unknown` (cannot be measured) — the same five words on the ring, the Guardrails row and the finding |
| Percent | each half of `budget_status` carries `pct`: an integer the ring prints, or `null` when the limit is off or the spend is unmeasurable. `None` is not `0` |
| Delivery | a **SNIFF finding**: `source="mycore"`, `rule="budget_near"`, severity `warn` (near) / `high` (over) — the SENSE board and the delivery chain that already has quiet hours, the digest cap, PAUSE and mark-first semantics. No second notifier exists |
| Dedup | the trigger is `day | limit | band`, never the number: climbing 70 → 75 → 80% says **one** sentence per UTC day per limit; crossing into `over` is a second, louder one; a new UTC day is a new trigger |
| Cost | **zero model tokens.** Arithmetic is not a model's job: the module imports no client, no HTTP library and no socket |
| Throttle | `ALERT_TTL = 600 s` in-process, so the per-turn hook costs one findings-file read per ten minutes, not one per turn. `maybe_alert` returns `{"checked": False}` when it skipped — "did not look" is never confused with "nothing to say" |
| Fail-soft | a read-only state dir (or a locked findings file) loses the alert, never a turn: the hook catches everything and reports `error` |

## Where it runs

`AIDogService._gate(turns=True)` — an **admitted turn** is the moment a
nearly-spent budget becomes worth saying. `turns=False` (the pure automatic
legs: sniff sweep, evolution reflect) never checks, because those legs spend
no model tokens.

## What a person reads

Near (USD example), as the finding's summary:

> 74% of today's USD budget is used: USD 3.70 / 5.00 — the dog stops at 100%
> (reset 00:00 UTC). Raise the limit under Settings > Control, or let it
> reset.

Over:

> today's token guard is spent: 1,200,000 / 1,000,000 tokens — new turns are
> refused until 00:00 UTC. Raise the limit under Settings > Control.

In the console the ring and the Guardrails row print `NEAR USD 3.70 / USD
5.00 (74%)` in amber. The percent comes from the **server** (`budget.usd.pct`)
so the arc, the sentence and the row cannot disagree.

## Honest limits

- The threshold is a **warning**, not a brake. A person who ignores it still
  meets the wall at 100% — this car makes the wall announced, not absent.
- The meter counts what the **provider reported**. An unpriced model or an
  inactive meter leaves that half `unknown`, and `unknown` never warns: no
  percentage is invented for a number nobody measured.
- The check rides the telegram service's turn path. A machine that only uses
  the console and never sends a turn sees the ring and the Guardrails row,
  which read the same numbers; the finding arrives with the first turn of the
  day.
- Two processes share `data/findings.json`; the write is an atomic replace, so
  a lost update can only drop a duplicate warning, never a real one.

## Evidence

- Core `test_quota`: 22 legs (threshold and refusal boundary, unmeasurable
  halves, percent parity with the ring, alert selection, sentences with
  numbers and the fix, one finding per band, the trigger shape, the over
  crossing, the UTC rollover, the throttle's `checked: False`, the read-only
  state dir, the read model, and the no-egress source scan).
- Smoke: `budget` halves carry `pct` (number or `null`); `_spent_state(7.4,
  10)` is `("near", 74)` while 6.9/10 stays `ok`.
- Frontend `test_budget_near` OQ-1…OQ-7: the row and the ring in a real
  browser, `OK` for an ordinary day, `UNKNOWN` with no percentage for an
  unmeasured one, no ring when every limit is off, and the zh pack.
